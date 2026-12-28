"""The compiled kernel computes what PyTorch computes: outputs, gradients, and which weights it uses."""
import copy
import unittest

import numpy as np
import torch

from polylearn import kernel
from polylearn.encoding import BITMASKS, CATEGORICAL, CHANNELS, INDEX, INPUTS, KINDS, OFF_BOARD
from polylearn.model import FEATURES, OPTIONAL, Ensemble, PolyNet, fresh


def network(seed=0, **config):
    model = fresh(seed, **dict(dict(width=32, blocks=2, hidden=64), **config))
    with torch.no_grad():
        for p in model.parameters():                    # many layers start at zero, which would hide mistakes
            p.add_(torch.randn_like(p) * 0.05)
    return model.eval()


def decisions(sizes, seed=0):
    """Random boards of the given (h, w), input vectors and action lists, some without tiles."""
    rng = np.random.default_rng(seed)
    boards, inputs, features = [], [], []
    for h, w in sizes:
        x = rng.random((len(CHANNELS), h, w)).astype(np.float32)
        for name, (vocabulary, _) in CATEGORICAL.items():
            x[INDEX[name]] = rng.integers(0, vocabulary, (h, w))
        for name in BITMASKS:
            x[INDEX[name]] = rng.integers(0, 256, (h, w))
        x[INDEX['unit_self']] = rng.random((h, w)) < .2
        x[INDEX['unit_enemy']] = (rng.random((h, w)) < .2) & (x[INDEX['unit_self']] == 0)
        f = np.stack([rng.integers(0, KINDS, 9), rng.integers(-1, w, 9), rng.integers(0, h, 9), rng.integers(-1, w, 9),
                      rng.integers(0, h, 9), rng.integers(-1, 99, 9), rng.integers(-1, 9, 9)], 1).astype(np.int32)
        f[f[:, 1] < 0, 2] = -1
        f[f[:, 3] < 0, 4] = -1
        boards.append(x)
        inputs.append(rng.standard_normal(INPUTS).astype(np.float32))
        features.append(f[:rng.integers(1, 10)])
    return boards, inputs, features


def padded(boards, inputs, features):
    from polylearn.encoding import pad_features, pad_planes
    return (torch.from_numpy(pad_planes(boards)), torch.from_numpy(np.stack(inputs)), *map(torch.from_numpy, pad_features(features)))


SIZES = [(5, 5), (11, 11), (4, 7), (9, 6), (1, 1)]


@unittest.skipUnless(kernel.functions(), f'no compiled kernel: {kernel.why()}')
class KernelTests(unittest.TestCase):
    def close(self, a, b, tolerance=2e-4):
        self.assertLess(float((a - b).detach().abs().max()), tolerance)

    def test_outputs(self):
        for features in (OPTIONAL, FEATURES, (), ('threat',), ('global', 'geometry')):
            model, lists = network(features=features), decisions(SIZES)
            aux = 'aux' in features
            x = padded(*lists)
            with torch.no_grad():
                fast = model(*x, aux=aux)
                with kernel.disabled():
                    slow = model(*x, aux=aux)
            self.close(fast[0], slow[0]); self.close(fast[1], slow[1])
            if aux:
                self.close(fast[2]['scalars'], slow[2]['scalars'])
                for i, (h, w) in enumerate(SIZES):      # outside a board nobody reads the territory
                    self.close(fast[2]['tiles'][i, :, :h, :w], slow[2]['tiles'][i, :, :h, :w])
            logits, value, mask = kernel.play(model, *lists)
            self.assertTrue(torch.equal(mask, x[3]))
            self.close(logits, slow[0]); self.close(value, slow[1])

    def test_gradients(self):
        for features in (OPTIONAL, ()):
            for sizes in ([(11, 11)] * 3, SIZES):
                model, x = network(3, features=features).train(), padded(*decisions(sizes, 1))
                aux = 'aux' in features
                def gradients():
                    model.zero_grad(set_to_none=True)
                    out = model(*x, aux=aux)
                    loss = torch.log_softmax(out[0].masked_fill(~x[3], -1e9), 1)[:, 0].sum() + (out[1] ** 2).sum()
                    if aux:
                        for i, (h, w) in enumerate(sizes):
                            loss = loss + (out[2]['tiles'][i, :, :h, :w] ** 2).sum()
                        loss = loss + out[2]['scalars'].sum()
                    loss.backward()
                    return {k: p.grad for k, p in model.named_parameters()}
                fast = gradients()
                with kernel.disabled():
                    slow = gradients()
                scale = max(float(g.norm()) for g in slow.values())
                for k, g in slow.items():
                    self.assertLess(float((fast[k] - g).norm()), 1e-3 * float(g.norm()) + 1e-5 * scale, k)

    def test_changed_weights_are_used(self):
        model, lists = network(), decisions(SIZES[:2])
        def check():
            with torch.no_grad(), kernel.disabled():
                expected = model(*padded(*lists))
            self.close(kernel.play(model, *lists)[1], expected[1])
        check()
        optimizer = torch.optim.Adam(model.parameters(), lr=0.01)
        model(*padded(*lists))[1].sum().backward(); optimizer.step(); check()
        model.load_state_dict(network(5).state_dict()); check()
        model.eval(); check()
        twin = copy.deepcopy(model)
        with torch.no_grad():
            twin.stem.bias.add_(1)
        check()
        self.assertGreater(float((kernel.play(twin, *lists)[1] - kernel.play(model, *lists)[1]).abs().max()), 1e-3)

    def test_two_batches_before_backward(self):
        model = network().train()
        a, b = padded(*decisions(SIZES[:2], 1)), padded(*decisions(SIZES[1:4], 2))
        model(*a)[1].sum().backward()
        expected = model.stem.weight.grad.clone()
        model.zero_grad()
        first = model(*a)[1].sum()
        model(*b)
        first.backward()
        self.close(model.stem.weight.grad, expected, 1e-6)

    def test_ensemble_and_fallback(self):
        lists = decisions(SIZES)
        both = Ensemble([network(1), network(2, blocks=3)]).eval()
        with torch.no_grad(), kernel.disabled():
            expected = both(*padded(*lists))
        logits, value, _ = kernel.play(both, *lists)
        self.close(logits, expected[0]); self.close(value, expected[1])
        odd = PolyNet(width=24, blocks=1, hidden=40).eval()             # not a multiple of 16: PyTorch does it
        self.assertIsNone(kernel.play(odd, *lists))
        self.assertEqual(odd(*padded(*lists))[1].shape, (len(SIZES),))
        hole = decisions([(5, 5)])
        hole[0][0][INDEX['terrain'], 2, 2] = OFF_BOARD                  # not a rectangle: PyTorch does it
        self.assertIsNone(kernel.play(network(), *hole))


if __name__ == '__main__':
    unittest.main()
