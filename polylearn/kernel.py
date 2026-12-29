"""The fast CPU path of PolyNet: ``polysharp/src/Polysharp.Kernels`` run inside this process.

The kernel computes what ``PolyNet.forward`` and its backward pass compute (Winograd convolutions, lookup
tables instead of embeddings, boards of different sizes without padding) several times faster than PyTorch
on one thread. PyTorch stays the reference and the fallback: without the .NET runtime, a built kernel or
AVX2, for a network whose width or hidden size is not a multiple of 16, or on a GPU, nothing changes but speed.

``PolyNet.forward`` uses it by itself, in training too (one autograd node for the whole network).
``play`` is the shorter way for choosing moves. ``POLYLEARN_KERNEL=0`` or ``disabled()`` switches it off.
"""
import contextlib
import ctypes
import os
from pathlib import Path
import shutil
import sys
import threading
import weakref

import numpy as np
import torch

from .encoding import BITMASKS, CATEGORICAL, EMPIRE, FEATURE_WIDTH, INDEX, INPUTS, KINDS, NUMERIC, OPPONENTS, PARAMETERS, SCALARS, turned, turned_actions

ROOT = Path(__file__).resolve().parents[1]
BUILD = Path(os.environ.get('POLYSHARP_DLL') or ROOT / 'polysharp/src/Polysharp.Cli/bin/Release/net9.0/polysharp.dll').parent
ENABLED = os.environ.get('POLYLEARN_KERNEL', '1') != '0'
CHANNELS = len(INDEX)
_functions = None               # None: not tried yet; False: not available here
_why = ''
_start = threading.Lock()
_nets = weakref.WeakKeyDictionary()


# ---------------------------------------------------------------- hosting .NET
def _dotnet_roots():
    found = shutil.which('dotnet')
    for root in (os.environ.get('DOTNET_ROOT'), Path(found).resolve().parent if found else None,
                 Path(os.environ.get('ProgramFiles', r'C:\Program Files')) / 'dotnet'):
        if root and (Path(root) / 'host/fxr').is_dir():
            yield Path(root)


def _host():
    """Start the .NET runtime in this process; returns the kernel's functions."""
    if sys.platform != 'win32':
        raise RuntimeError('only built for Windows')
    dll, config = BUILD / 'Polysharp.Kernels.dll', BUILD / 'polysharp.runtimeconfig.json'
    if not dll.is_file() or not config.is_file():
        raise RuntimeError(f'{dll} is not built')
    root = next(_dotnet_roots(), None)
    if root is None:
        raise RuntimeError('the .NET runtime was not found')
    versions = [p for p in (root / 'host/fxr').iterdir() if p.name.replace('.', '').isdigit()]
    fxr = ctypes.CDLL(str(max(versions, key=lambda p: tuple(map(int, p.name.split('.')))) / 'hostfxr.dll'))
    pointer = ctypes.c_void_p
    fxr.hostfxr_initialize_for_runtime_config.argtypes = [ctypes.c_wchar_p, pointer, ctypes.POINTER(pointer)]
    fxr.hostfxr_get_runtime_delegate.argtypes = [pointer, ctypes.c_int, ctypes.POINTER(pointer)]
    fxr.hostfxr_close.argtypes = [pointer]
    handle, delegate = pointer(), pointer()
    code = fxr.hostfxr_initialize_for_runtime_config(str(config), None, ctypes.byref(handle))
    if code < 0 or not handle:
        raise RuntimeError(f'hostfxr could not start ({code & 0xffffffff:#x})')
    code = fxr.hostfxr_get_runtime_delegate(handle, 5, ctypes.byref(delegate))      # 5: load_assembly_and_get_function_pointer
    fxr.hostfxr_close(handle)
    if code:
        raise RuntimeError(f'the .NET runtime could not start ({code & 0xffffffff:#x})')
    find = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_wchar_p, pointer, pointer,
                            ctypes.POINTER(pointer))(delegate.value)
    i, p = ctypes.c_int, pointer
    signatures = dict(Supported=(i,), Create=(p, p, p), Load=(i, p, p, i), Destroy=(None, p), Error=(i, p, i),
                      Forward=(i, p, i, p, p, p, p, p, p, p, p, p, p, p, i, i, p, i), Backward=(i, p, p, p, p, i, i, p, p))
    out = {}
    for name, signature in signatures.items():
        address = pointer()
        code = find(str(dll), 'Polysharp.Kernels.Exports, Polysharp.Kernels', name, pointer(-1), None, ctypes.byref(address))
        if code:
            raise RuntimeError(f'{name} is missing from {dll.name} ({code & 0xffffffff:#x})')
        out[name] = ctypes.CFUNCTYPE(*signature)(address.value)
    if not out['Supported']():
        raise RuntimeError('this processor has no AVX2')
    return out


def functions():
    """The kernel's functions, or None where it cannot run (``why`` tells the reason)."""
    global _functions, _why
    if _functions is None:
        with _start:
            if _functions is None:
                try:
                    _functions = _host()
                except Exception as error:  # noqa: BLE001 - optional: PyTorch does the work instead
                    _functions, _why = False, str(error)
    return _functions or None


def why():
    """Why the kernel is not in use ('' when it is)."""
    return '' if ENABLED and functions() else _why if ENABLED else 'switched off'


@contextlib.contextmanager
def disabled():
    """Everything inside runs on PyTorch alone."""
    global ENABLED
    before, ENABLED = ENABLED, False
    try:
        yield
    finally:
        ENABLED = before


# ---------------------------------------------------------------- one network
def _layout(model, names):
    """The integers and floats that describe a PolyNet, in the order Net.cs reads them."""
    offsets, at = {}, 0
    for name, p in names:
        offsets[name] = at
        at += p.numel()
    c = model.config

    def layer(name):
        return [offsets.get(name + '.weight', -1), offsets.get(name + '.bias', -1)]
    ints = [c['width'], c['blocks'], c['hidden'], at, SCALARS, EMPIRE, KINDS, PARAMETERS, OPPONENTS, len(CATEGORICAL)]
    for k, (vocabulary, size) in CATEGORICAL.items():
        ints += [INDEX[k], vocabulary, size, offsets[f'embed.{k}.weight']]
    ints += [len(BITMASKS)] + [INDEX[k] for k in BITMASKS] + [len(NUMERIC)] + [INDEX[k] for k in NUMERIC]
    ints += [INDEX[k] for k in ('unit_type', 'unit_health', 'unit_self', 'unit_enemy', 'terrain')]
    ints += layer('stem') + layer('threat_stem')
    for k in range(c['blocks']):
        ints += layer(f'tower.{k}.a') + layer(f'tower.{k}.b') + layer(f'tower.{k}.g')
    for name in ('scalar.0', 'trunk.0', 'trunk.2', 'value.0', 'value.2'):
        ints += layer(name)
    ints += [offsets[k] for k in ('kind.weight', 'parameter.weight', 'opponent.weight', 'no_tile')]
    for name in ('action', 'context', 'score.1', 'score.3'):
        ints += layer(name)
    ints += [offsets.get('distance.weight', -1)] + layer('empire.0') + layer('empire.2') + layer('aux_tiles') + layer('aux_scalar')
    floats = np.concatenate([np.array(list(NUMERIC.values()), np.float32), model.threat_scale.cpu().numpy().ravel(),
                             model.units.cpu().numpy().ravel()]).astype(np.float32)
    return np.array(ints, np.int32), floats


def _at(array):
    return array.__array_interface__['data'][0]


class Kernel:
    """The compiled twin of one PolyNet. It copies the weights whenever they have changed."""

    def __init__(self, model):
        names = list(model.named_parameters())
        self.params = [p for _, p in names]
        self.aux = [name.startswith('aux_') for name, _ in names]
        self.f, self.lock = functions(), threading.RLock()
        ints, floats = _layout(model, names)
        self.net = self.f['Create'](_at(ints), _at(floats))
        if not self.net:
            raise RuntimeError(self._error())
        weakref.finalize(self, self.f['Destroy'], self.net)
        self.loaded, self.trains, self.stamp = None, False, 0

    def _error(self):
        text = ctypes.create_string_buffer(500)
        return text.raw[:self.f['Error'](ctypes.addressof(text), 500)].decode('utf-8', 'replace')

    def _load(self, train):
        # In-place changes (optimizer steps, load_state_dict) raise a tensor's version; writes through ``p.data`` do
        # not, so PolyNet.train() and .eval() also forget the copy.
        state = [(p._version, p.data_ptr()) for p in self.params]
        if state == self.loaded and (self.trains or not train):
            return
        flat = torch.cat([p.detach().reshape(-1) for p in self.params]).numpy()
        if self.f['Load'](self.net, _at(flat), int(train)) < 0:
            raise RuntimeError(self._error())
        self.loaded, self.trains = state, train

    def run(self, planes, sizes, strides, inputs, counts, features, aux=None, keep=False):
        """``planes``: the address of every board (float32); ``sizes`` (h, w) and ``strides`` (row, plane): int32 arrays
        [B]; ``features``: int32 [N, 7], the decisions' actions one after the other. ``aux``: (H, W) of the
        auxiliary maps. Returns the actions' logits [N], the values [B] and the auxiliary outputs, or None
        for a board whose padding is not simply below and to the right."""
        n, b = len(features), len(counts)
        planes = np.asarray(planes, np.int64)
        logits, value = np.empty(n, np.float32), np.empty(b, np.float32)
        tiles = np.empty((b, 6) + aux, np.float32) if aux else None
        finals = np.empty((b, 2), np.float32) if aux else None
        h, w = aux or (0, 0)
        with self.lock:
            self._load(keep)
            code = self.f['Forward'](self.net, b, _at(planes), _at(sizes[0]), _at(sizes[1]), _at(strides[0]), _at(strides[1]), _at(inputs),
                                     _at(counts), _at(features), _at(logits), _at(value), _at(tiles) if aux else None, h, w,
                                     _at(finals) if aux else None, int(keep))
            self.stamp += 1
            stamp = self.stamp
        if code < 0:
            raise RuntimeError(self._error())
        return None if code else (logits, value) + ((tiles, finals) if aux else ()), stamp

    def forward(self, planes, scalars, features, mask, aux=False):
        """``PolyNet.forward`` for padded CPU tensors; None when PyTorch has to do it."""
        planes = planes.detach().to(torch.float32).contiguous().numpy()
        b, _, h, w = planes.shape
        lengths = mask.sum(1, dtype=torch.int32).numpy()
        call = dict(planes=_at(planes) + np.arange(b, dtype=np.int64) * (CHANNELS * h * w * 4),
                    sizes=(np.full(b, h, np.int32), np.full(b, w, np.int32)), strides=(np.full(b, w, np.int32), np.full(b, h * w, np.int32)),
                    inputs=scalars.detach().to(torch.float32).contiguous().numpy(), counts=lengths,
                    features=features[mask].to(torch.int32).contiguous().numpy(), aux=(h, w) if aux else None)
        if torch.is_grad_enabled() and any(p.requires_grad for p in self.params):
            box = {}
            outs = _Network.apply(self, call, planes, box, *self.params)
            if box.get('refused'):
                return None
        else:
            outs, _ = self.run(**call)
            if outs is None:
                return None
            outs = tuple(torch.from_numpy(o) for o in outs)
        logits = outs[0].new_full(mask.shape, -1e9).masked_scatter(mask, outs[0])
        return (logits, outs[1], dict(tiles=outs[2], scalars=outs[3])) if aux else (logits, outs[1])

    def gradient(self, grads, aux):
        flat = np.empty(sum(p.numel() for p in self.params), np.float32)
        grads = [g.contiguous().numpy() for g in grads]
        h, w = aux or (0, 0)
        code = self.f['Backward'](self.net, _at(grads[0]), _at(grads[1]), _at(grads[2]) if aux else None, h, w, _at(grads[3]) if aux else None, _at(flat))
        if code:
            raise RuntimeError(self._error() if code < 0 else 'no forward pass to differentiate')
        out, at = [], 0
        flat = torch.from_numpy(flat)
        for p, head in zip(self.params, self.aux):
            out.append(None if head and not aux else flat[at:at + p.numel()].view(p.shape))
            at += p.numel()
        return out


class _Network(torch.autograd.Function):
    """The whole network as one node of PyTorch's graph."""

    @staticmethod
    def forward(ctx, kernel, call, planes, box, *params):
        outs, ctx.stamp = kernel.run(**call, keep=True)
        if outs is None:
            box['refused'] = True
            return torch.zeros(0)
        ctx.kernel, ctx.call, ctx.planes = kernel, call, planes            # ``call`` holds only the address of ``planes``
        return tuple(torch.from_numpy(o) for o in outs)

    @staticmethod
    def backward(ctx, *grads):
        kernel = ctx.kernel
        with kernel.lock:
            if kernel.stamp != ctx.stamp:                                   # another batch went through in between
                _, ctx.stamp = kernel.run(**ctx.call, keep=True)
            return (None, None, None, None, *kernel.gradient(grads, ctx.call['aux']))


def forget(model):
    """Call after changing a model's modules, or its weights behind PyTorch's back."""
    _nets.pop(model, None)


def of(model):
    """The ``Kernel`` of a PolyNet, or None where PyTorch must run it."""
    if not ENABLED:
        return None
    net = _nets.get(model)
    if net is None:
        weight = model.stem.weight
        usable = (weight.device.type == 'cpu' and weight.dtype == torch.float32 and not model.config['width'] % 16
                  and not model.config['hidden'] % 16 and functions())
        net = _nets[model] = Kernel(model) if usable else False
    return net or None


def play(model, planes, inputs, features):
    """Logits (B, A), mask (B, A) and values (B) of decisions given as lists: boards ``[C, h, w]`` (float32, any
    sizes), input vectors and action features. None when PyTorch must do it."""
    members = list(getattr(model, 'members', (model,)))
    if not all(hasattr(m, 'stem') for m in members):
        return None
    nets = [of(m) for m in members]
    if not all(nets):
        return None
    x = np.zeros((len(planes), INPUTS), np.float32)
    given = np.stack(inputs)
    x[:, :given.shape[1]] = given
    counts = np.array([len(f) for f in features], np.int32)
    mask = np.arange(max(1, counts.max())) < counts[:, None]
    outs = []
    for k in range(getattr(model, 'symmetries', 1)):
        boards = [np.ascontiguousarray(turned(p, k), np.float32) for p in planes]
        actions = [turned_actions(f, k, *p.shape[1:]) for f, p in zip(features, planes)] if k else features
        h, w = np.array([p.shape[1:] for p in boards], np.int32).T.copy()
        call = dict(planes=[_at(p) for p in boards], sizes=(h, w), strides=(w, h * w), inputs=x, counts=counts,
                    features=np.ascontiguousarray(np.concatenate(actions), np.int32).reshape(-1, FEATURE_WIDTH))
        for net in nets:
            got, _ = net.run(**call)
            if got is None:
                return None
            logits = np.full(mask.shape, -1e9, np.float32)
            logits[mask] = got[0]
            outs.append((torch.from_numpy(logits), torch.from_numpy(got[1])))
    mask = torch.from_numpy(mask)
    return (*(model.combine(outs, mask) if hasattr(model, 'members') else outs[0]), mask)
