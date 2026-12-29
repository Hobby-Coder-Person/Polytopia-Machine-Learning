"""Proximal policy optimisation over one generation of self-play decisions.

Reward for a seat between two of its own decisions is the change of the
potential ``shaping * (own score - best opponent score) / 1000 + city_shaping *
(own cities - opponent cities)``; its last decision also receives the game
result (+1 win, 0 draw, -1 loss; less for a game only adjudicated at a cap). Potential-based
shaping keeps the optimal policy of the win/loss game while giving every turn
a signal. Advantages use GAE over that seat's decision sequence (gamma = 1).

With a ``teacher`` (the imitation model a run started from), ``teacher_coef``
adds KL(teacher || policy) on the same states, so early self-play generations
stay close to what imitation taught while PPO improves on it.

The prequential value loss scores each decision's value *before* training,
against its Monte-Carlo return, so it measures prediction on unseen games.

Auxiliary targets (a model with the ``aux`` part, ``aux_coef`` > 0): every decision also learns to
predict the territory map the same seat will observe ``aux_horizon`` turns later and at its last
decision of the game, and the game's final score and city leads (``aux_targets``). They are dense,
cheap, and come from data the rollout already holds; they shape the tower but never the choice of
action directly.

Exploration (``Game.explore``, arena.explore_proposal). Some decisions are drawn from a mixture of the
network and a kind-stratified random proposal, so that attacks, research and other rare actions keep
being tried after the policy has settled. Their stored ``logp`` is the mixture's, so PPO's ratio is
against the policy that really acted; ``net_logp`` is the network's own. With the clipped surrogate a
random move that turned out better than expected raises its probability (the ratio pi/mu is below 1, the
unclipped side for a positive advantage), one that turned out worse is clipped and teaches nothing.
GAE cuts its trace at an explored decision by c = min(1, pi/mu) (Retrace, Munos et al. 2016), so an
earlier decision's advantage is not blamed for a later random move. KL early stopping and the clip
fraction are measured on decisions where exploration was possible excluded. ``sil_coef`` adds
self-imitation (Oh et al. 2018) on the decisions the proposal drew (``explored``) only: -A+ log pi(a) with the normalised positive advantage, so a discovery the
surrogate would learn at weight pi/mu is learned at full weight.

Advantage filtering (``adv_keep`` < 1): the epochs see only that share of the decisions, those with the
largest |advantage| (explored ones always), as the 2026 superhuman Generals.io agent does (Straka &
Schmid). Decisions whose outcome matched the value estimate carry almost no policy gradient; on this
CPU training takes longer than self-play, so skipping them is the cheapest wall-clock saving.
"""

import numpy as np
import torch
import torch.nn.functional as F

from .encoding import INDEX, SYMMETRIES, extent_of, pad_features, ragged, subset, turned, turned_actions
from .model import entropy as policy_entropy, masked_log_softmax


def targets(data, finals, shaping=0.25, lam=0.95, city_shaping=0.0, strategy_reward=0.0, lead=True, turn_lam=0.0,
            value_lam=0.0):
    """Return (advantages, lambda-returns, Monte-Carlo returns) for every decision.

    ``finals[(game, seat)] = (result, final score lead, final city lead)``, result in [-1, 1].
    With ``lead`` the shaping potential ends at the final score and city lead, so the return is
    the result plus the final lead (a large lead is worth several wins on a big map). Without it
    the potential ends at zero: shaping stays purely potential-based and still credits every
    turn's progress, but the return is the result alone (less the starting potential), so the
    policy is optimised for winning.
    ``strategy_reward`` adds potential-based shaping for following a given strategy code:
    potential ``strategy_reward * strategy.following`` (its value at the last decision is
    the terminal potential, so it never changes which result is best).
    ``turn_lam`` > 0 makes the GAE decay follow turns: ``turn_lam`` where a turn ends and ``lam``
    between two decisions of one turn. A turn is 10-40 decisions, so a plain ``lam`` of 0.95 per
    decision forgets most of the credit before the opponent has even replied.
    ``value_lam`` > 0 gives the critic its own lambda (per decision). With 0 it learns from the same
    lambda-returns as the policy, which at 0.95 are the critic's own estimates half a turn later: it then
    hardly learns who wins (measured: a larger error than always predicting a draw). 1 is the game's return."""
    n = len(data['action'])
    adv, mc, long = np.zeros(n, np.float32), np.zeros(n, np.float32), np.zeros(n, np.float32)
    follow = None
    if strategy_reward:
        from .strategy import following
        follow = strategy_reward * following(data)
    order = np.lexsort((data['step'], data['seat'], data['game']))
    value, potential, cities = data['value'], data['potential'], data['cities']
    trace = traces(data)
    turn = np.rint(data['scalars'][:, 0].astype(np.float64) * 100).astype(np.int64) if turn_lam > 0 else None
    boundaries = np.flatnonzero(np.diff(data['game'][order]) | np.diff(data['seat'][order])) + 1
    for chunk in np.split(order, boundaries):
        if not len(chunk):
            continue
        key = (int(data['game'][chunk[0]]), int(data['seat'][chunk[0]]))
        result, final, final_cities = finals[key]
        if not lead:
            final, final_cities = 0.0, 0.0
        rewards = (shaping * np.diff(np.append(potential[chunk], final))
                   + city_shaping * np.diff(np.append(cities[chunk], final_cities)))
        if follow is not None:
            rewards = rewards + np.diff(np.append(follow[chunk], follow[chunk[-1]]))
        rewards[-1] += result
        values = np.append(value[chunk], 0.0)
        decay = np.full(len(chunk), lam)
        if turn is not None:
            decay[:-1][np.diff(turn[chunk]) != 0] = turn_lam
        # A plain loop over Python floats: indexing NumPy arrays one element at a time costs ten times as much.
        cuts = np.append(trace[chunk[1:]], 1.0)
        gae, far, near = 0.0, 0.0, []
        distant = []
        for delta, d, cut in zip((rewards + values[1:] - values[:-1])[::-1].tolist(), decay[::-1].tolist(), cuts[::-1].tolist()):
            gae = delta + d * gae * cut
            far = delta + value_lam * far * cut
            near.append(gae)
            distant.append(far)
        adv[chunk], long[chunk] = near[::-1], distant[::-1]
        mc[chunk] = np.cumsum(rewards[::-1])[::-1]
    return adv, (long if value_lam > 0 else adv) + value, mc


def traces(data):
    """Retrace trace coefficient min(1, pi/mu) of every decision: 1 on-policy, below 1 when the
    behaviour policy (``logp``) gave the chosen action more probability than the network (``net_logp``)."""
    if 'net_logp' not in data:
        return np.ones(len(data['action']), np.float32)
    return np.minimum(1.0, np.exp(data['net_logp'] - data['logp'])).astype(np.float32)


def exploring(data):
    """Decisions whose behaviour probability differs from the network's (exploration was possible)."""
    if 'net_logp' not in data:
        return np.zeros(len(data['action']), bool)
    return np.abs(data['net_logp'] - data['logp']) > 1e-5


def explored(data):
    """Decisions whose action the exploration proposal drew (rollouts without the flag: where the network
    gave the action less than half the behaviour probability)."""
    if 'explored' in data:
        return data['explored'].astype(bool)
    if 'net_logp' not in data:
        return np.zeros(len(data['action']), bool)
    return data['net_logp'] - data['logp'] < np.log(0.5)


def aux_targets(data, finals, horizon=5):
    """Indices and values the auxiliary heads learn from, for every decision.

    ``near[i]``: the seat's last decision at most ``horizon`` turns after decision ``i`` (the game's
    last one if it ends sooner); ``end[i]``: the seat's last decision of the game; ``lead[i]``: the
    final (score lead / 1000, city lead / 5) from ``finals``, clipped to [-3, 3]."""
    n = len(data['action'])
    near, end = np.arange(n), np.arange(n)
    lead = np.zeros((n, 2), np.float32)
    turn = np.rint(data['scalars'][:, 0].astype(np.float64) * 100).astype(np.int64)   # observed scalar 0: turn / 100
    order = np.lexsort((data['step'], data['seat'], data['game']))
    boundaries = np.flatnonzero(np.diff(data['game'][order]) | np.diff(data['seat'][order])) + 1
    for chunk in np.split(order, boundaries):
        if not len(chunk):
            continue
        turns = np.maximum.accumulate(turn[chunk])
        near[chunk] = chunk[np.searchsorted(turns, turns + horizon, side='right') - 1]
        end[chunk] = chunk[-1]
        key = (int(data['game'][chunk[0]]), int(data['seat'][chunk[0]]))
        if key in finals:
            _, score_lead, city_lead = finals[key]
            lead[chunk] = (score_lead, city_lead / 5.0)
    return dict(near=near, end=end, lead=np.clip(lead, -3, 3))


def territory(data, indices, size):
    """Territory classes (0 none, 1 own, 2 enemy) and a mask of the tiles the seat saw, (B,H,W) each,
    from the observations ``indices`` cropped to ``size``."""
    planes = data['planes'][indices][:, :, :size, :size]
    own = planes[:, INDEX['owner_self']] > 0
    enemy = planes[:, INDEX['owner_enemy']] > 0
    classes = np.where(own, 1, np.where(enemy, 2, 0))
    seen = (planes[:, INDEX['visible']] > 0) & (planes[:, INDEX['terrain']] >= 0)
    return torch.from_numpy(classes.astype(np.int64)), torch.from_numpy(seen)


def aux_loss(out, data, index, aux, size, device, view=0):
    """Mean territory cross-entropy (near and end) over seen tiles plus the final-lead regression.
    ``view``: the symmetry (encoding.turned) in which the network saw the boards."""
    tiles = out['tiles']
    loss = tiles.new_zeros(())
    for k, name in enumerate(('near', 'end')):
        classes, seen = (turned(t, view).to(device) for t in territory(data, aux[name][index], size))
        ce = F.cross_entropy(tiles[:, 3 * k:3 * k + 3], classes, reduction='none')
        loss = loss + (ce * seen).sum() / seen.sum().clamp(min=1)
    lead = torch.from_numpy(aux['lead'][index]).to(device)
    return loss + F.smooth_l1_loss(out['scalars'], lead)


def batch(data, indices):
    """Tensors for the decisions ``indices``; planes are cropped to the largest board among them."""
    planes = data['planes'][indices]
    if 'extent' in data and len(indices):
        e = int(data['extent'][indices].max())
        planes = planes[:, :, :e, :e]
    planes = torch.from_numpy(planes.astype(np.float32))
    scalars = torch.from_numpy(data['scalars'][indices])
    features, mask = pad_features(ragged(data, indices))
    return planes, scalars, torch.from_numpy(features), torch.from_numpy(mask)


def kept(adv, share, always=None):
    """Mask of the decisions training uses: all, or the ``share`` with the largest |advantage| plus ``always``."""
    n = len(adv)
    if share >= 1 or n == 0:
        return np.ones(n, bool)
    threshold = np.quantile(np.abs(adv), 1 - share)
    keep = np.abs(adv) >= threshold
    return keep | always if always is not None else keep


def minibatches(data, n, size, rng, keep=None):
    """Shuffled minibatches of at most ``size`` decisions, each from boards of a single size
    (so no batch carries padding), in shuffled order. A size's decisions are split into
    near-equal chunks, so no minibatch is a tiny remainder. ``keep``: a mask of the decisions to use."""
    extent = extent_of(data)[:n]
    chunks = []
    for value in np.unique(extent):
        group = rng.permutation(np.flatnonzero((extent == value) & (keep if keep is not None else True)))
        if not len(group):
            continue
        chunks += [np.sort(c) for c in np.array_split(group, -(-len(group) // size))]
    return [chunks[k] for k in rng.permutation(len(chunks))]


def prequential(data, mc):
    """Value loss and sign accuracy of the network that generated the data."""
    if not len(mc):
        return dict(value_loss=None, value_sign=None)
    v = data['value']
    decided = np.abs(mc) > 1e-6
    return dict(value_loss=float(np.mean((v - mc) ** 2)), value_constant=float(np.var(mc)),      # what a constant would score
                value_sign=float(np.mean(np.sign(v[decided]) == np.sign(mc[decided]))) if decided.any() else None)


STATS = ('policy', 'value', 'entropy', 'aux', 'sil', 'teacher_kl', 'kl', 'clipfrac', 'tame', 'kl_all', 'clip_all')


def minibatch_loss(model, data, index, a, ret, cfg, whole, aux=None, teacher=None, device='cpu'):
    """The PPO loss of the decisions ``index`` as their share of a minibatch.

    ``a``: their advantages, already normalised over the minibatch; ``whole = (size, explored)``: the
    minibatch's number of decisions and of explored ones. Losses of the parts of a minibatch add up to the
    loss of the whole (parallel.py computes parts in several processes); only the territory loss, a mean
    over seen tiles, is weighted by decisions instead of tiles then. ``cfg``: clip, value_coef,
    entropy_coef, teacher_coef, aux_coef, sil_coef, temperature. Returns (loss, STATS sums)."""
    n, picked_total = whole
    share = len(index) / n
    planes, scalars, features, mask = (t.to(device) for t in batch(data, index))
    use_aux = aux is not None and cfg['aux_coef'] > 0 and hasattr(model, 'aux_tiles')
    out = model(planes, scalars, features, mask, **(dict(aux=True) if use_aux and not cfg.get('symmetry') else {}))
    heat = cfg.get('temperature', 1.0)
    logits, value = out[0] / heat, out[1]                        # the policy that played: softmax(logits / temperature)
    logp_all = masked_log_softmax(logits, mask)
    action = torch.from_numpy(data['action'][index]).to(device)
    logp = logp_all.gather(1, action.unsqueeze(1)).squeeze(1)
    old = torch.from_numpy(data['logp'][index]).to(device)
    a = torch.as_tensor(a).to(device)
    ratio, clip = (logp - old).exp(), cfg['clip']
    policy_loss = -torch.min(ratio * a, ratio.clamp(1 - clip, 1 + clip) * a).sum() / n
    target = torch.from_numpy(ret[index]).to(device)
    taught = torch.isfinite(target)                              # train(value_share): the others have no target
    taught_n = n * cfg.get('value_share', 1.0)
    turn, view, rows = cfg.get('symmetry', False), 0, taught
    if turn:                                                     # the critic (and the auxiliary heads) learn on turned boards
        rows = taught.nonzero().squeeze(1)
        view = int(index.sum()) * 2654435761 % 2 ** 32 * SYMMETRIES >> 32
        if len(rows):
            h, w = planes.shape[-2:]
            out = model(turned(planes[rows], view).contiguous(), scalars[rows], turned_actions(features[rows][:, :1], view, h, w),
                        mask[rows][:, :1], **(dict(aux=True) if use_aux else {}))
            value_loss = (out[1] - target[rows]).pow(2).sum() / taught_n
        else:
            value_loss = policy_loss * 0
    else:
        value_loss = ((value - torch.where(taught, target, 0)) * taught).pow(2).sum() / taught_n
    ent = policy_entropy(logp_all, mask).sum() / n
    loss = policy_loss + cfg['value_coef'] * value_loss - cfg['entropy_coef'] * ent
    zero = loss.detach() * 0
    sil = extra = teacher_kl = zero
    if cfg['sil_coef'] > 0 and picked_total:
        picked = torch.from_numpy(explored_rows(data, index)).to(device)
        sil = -((a.clamp(0, 3) * picked).detach() * logp).sum() / picked_total
        loss = loss + cfg['sil_coef'] * sil
    if use_aux and (not turn or len(rows)):
        extra = aux_loss(out[2], data, index[rows.cpu().numpy()] if turn else index, aux, planes.shape[-1], device, view)
        extra = extra * (len(rows) / taught_n if turn else share)
        loss = loss + cfg['aux_coef'] * extra
    if teacher is not None and cfg['teacher_coef'] > 0:
        with torch.no_grad():
            t_logp = masked_log_softmax(teacher(planes, scalars, features, mask)[0] / heat, mask)
        teacher_kl = (t_logp.exp() * (t_logp - logp_all)).masked_fill(~mask, 0).sum() / n
        loss = loss + cfg['teacher_coef'] * teacher_kl
    with torch.no_grad():
        tame = torch.from_numpy(~exploring({k: data[k][index] for k in ('action', 'logp', 'net_logp') if k in data})).to(device)
        kl = (ratio - 1) - (logp - old)                                      # low-variance KL estimator
        clipped = ((ratio - 1).abs() > clip).float()
        sums = [float(x) for x in (policy_loss, value_loss, ent, extra, sil, teacher_kl, kl[tame].sum(), clipped[tame].sum(),
                                   tame.sum(), kl.sum(), clipped.sum())]
    return loss, np.array(sums)


def only(data, aux, used, lazy=False):
    """The decisions ``used`` (a mask) of ``data`` with those whose boards their auxiliary targets are read from:
    (data, aux, the row numbers kept)."""
    held = used.copy()
    if aux is not None:
        held[aux['near'][used]] = held[aux['end'][used]] = True
    rows = np.flatnonzero(held)
    if aux is not None:
        place = np.maximum(np.cumsum(held) - 1, 0)               # only meaningful for the targets of used rows
        aux = {k: place[v[rows]] if k in ('near', 'end') else v[rows] for k, v in aux.items()}
    return subset(data, rows, lazy), aux, rows


def explored_rows(data, index):
    """``explored`` for the decisions ``index`` only."""
    return explored({k: data[k][index] for k in ('action', 'explored', 'net_logp', 'logp') if k in data})


def normalised(adv, index):
    """Advantages of one minibatch, standardised (a single decision teaches nothing)."""
    a = adv[index]
    return ((a - a.mean()) / (a.std(ddof=1) + 1e-8) if len(a) > 1 else a * 0).astype(np.float32)


def train(model, optimizer, data, adv, ret, epochs=2, minibatch=1024, clip=0.2, value_coef=0.5,
          entropy_coef=0.01, max_grad_norm=1.0, target_kl=0.05, seed=0, progress=None, should_stop=None,
          teacher=None, teacher_coef=0.0, device='cpu', aux=None, aux_coef=0.0, sil_coef=0.0, adv_keep=1.0,
          processes=0, value_share=1.0, symmetry=False, temperature=1.0):
    """In-place PPO epochs (on ``device``; the model and teacher must already be there). Returns per-epoch statistics.
    ``aux`` (from ``aux_targets``) with ``aux_coef`` > 0 adds the auxiliary loss for a model with the ``aux`` part.
    ``value_share`` < 1 teaches the value on that random share of the decisions only, another one each epoch: all
    ~1,000 decisions of a game have its one result as their target, so a critic trained on every one memorises the games.
    ``symmetry`` shows the critic and the auxiliary heads each of their boards turned or mirrored at random
    (encoding.turned), which changes neither who wins nor the policy's inputs.
    ``temperature``: the one the games were played at. The policy that is trained is the one that played.
    ``processes`` > 0 computes every minibatch's gradient in that many single-threaded processes (CPU only)."""
    n = len(adv)
    if n == 0:
        return []
    cfg = dict(clip=clip, value_coef=value_coef, entropy_coef=entropy_coef, teacher_coef=teacher_coef, aux_coef=aux_coef,
               sil_coef=sil_coef, symmetry=symmetry, temperature=temperature)
    drawn = explored(data)
    chosen = kept(adv, adv_keep, drawn)
    lot = np.random.default_rng([seed, 1]).random(n)

    def taught(epoch):
        """The decisions that teach the critic: a new share every epoch, until all have been used."""
        return (lot - epoch * value_share % 1) % 1 < value_share if value_share < 1 else np.zeros(n, bool)
    parallel = processes > 0 and str(device) == 'cpu'
    used = chosen.copy()
    for epoch in range(epochs):
        used |= taught(epoch)
    if used.mean() < 0.9:                                        # the others would only fill the memory
        data, aux, rows = only(data, aux, used, lazy=parallel)
        n = len(rows)
        adv, ret, lot, chosen, drawn, used = (a[rows] for a in (adv, ret, lot, chosen, drawn, used))
    everything, ret = ret, np.array(ret, np.float32)

    def begin(epoch, targets):
        """The decisions of an epoch; ``targets`` gets the returns the critic learns in it (NaN: none)."""
        if value_share >= 1:
            return chosen
        teach = taught(epoch) & used
        targets[...] = np.where(teach, everything, np.nan)
        return chosen | teach                                    # not only the surprising decisions: that would bias it
    if value_share < 1:
        keep = begin(0, ret)
        cfg['value_share'] = max(float(np.isfinite(ret[keep]).mean()), 1 / n)
    if parallel:
        from .parallel import Trainers
        with Trainers(processes, model, data, ret, cfg, minibatch, aux, teacher) as pool:
            return _epochs(model, optimizer, data, adv, pool.gradient, epochs, minibatch, max_grad_norm, target_kl, seed,
                           progress, should_stop, drawn, lambda epoch: begin(epoch, pool.shared.arrays['ret']))

    def gradient(index, a, picked):
        loss, sums = minibatch_loss(model, data, index, a, ret, cfg, (len(index), picked), aux, teacher, device)
        if torch.isfinite(loss):
            loss.backward()
        else:
            sums[0] = np.nan
        return sums

    return _epochs(model, optimizer, data, adv, gradient, epochs, minibatch, max_grad_norm, target_kl, seed, progress,
                   should_stop, drawn, lambda epoch: begin(epoch, ret))


def _epochs(model, optimizer, data, adv, gradient, epochs, minibatch, max_grad_norm, target_kl, seed, progress, should_stop, drawn, begin):
    """The optimiser's side of ``train``: ``gradient(index, advantages, explored count)`` leaves a minibatch's
    gradient in the parameters and returns its STATS (a policy loss of NaN: skip the step). ``begin(epoch)`` prepares
    an epoch (from 0) and returns the mask of its decisions."""
    n = len(adv)
    model.train()
    rng = np.random.default_rng(seed)
    history, done, total = [], 0, None
    for epoch in range(epochs):
        sums = dict(policy=0.0, value=0.0, entropy=0.0, kl=0.0, clipfrac=0.0, teacher_kl=0.0, aux=0.0, sil=0.0)
        stop, skipped, batches = False, 0, 0
        chunks = minibatches(data, n, minibatch, rng, begin(epoch))
        total = total or epochs * len(chunks)
        for index in chunks:
            optimizer.zero_grad(set_to_none=True)
            got = dict(zip(STATS, gradient(index, normalised(adv, index), int(drawn[index].sum()))))
            if not np.isfinite(got['policy'] + got['value']):         # never let one bad minibatch poison the weights
                skipped += 1
                continue
            torch.nn.utils.clip_grad_norm_(model.parameters(), max_grad_norm)
            optimizer.step()
            # KL and clipping are measured on on-policy decisions, when there are any.
            tame = got['tame']
            kl = got['kl'] / tame if tame else got['kl_all'] / len(index)
            got['clipfrac'] = got['clipfrac'] / tame if tame else got['clip_all'] / len(index)
            got['kl'] = kl
            for name in sums:
                sums[name] += got[name]
            batches += 1
            done += 1
            if progress:
                progress(done, total)
            if target_kl and kl > 1.5 * target_kl:
                stop = True
                break
            if should_stop and should_stop():
                stop = True
                break
        b = max(1, batches)
        history.append(dict(epoch=epoch + 1, **{k: float(v / b) for k, v in sums.items()}, early_stop=stop, skipped=skipped))
        if stop:
            break
    model.eval()
    return history


def fit_critic(model, data, target, epochs=2, minibatch=512, lr=3e-4, kl_coef=1.0, seed=0, progress=None, processes=0,
               symmetry=True):
    """Train the value on ``target`` in place while a KL term to the model's own starting policy keeps its
    play (the auxiliary phase of Phasic Policy Gradient, Cobbe et al. 2021). For a model whose critic is
    poor, or whose reward definition changes: PPO's advantages are only as good as the critic.
    This is ``train`` with zero advantages and the model as its own teacher."""
    import copy
    reference = copy.deepcopy(model).eval()
    return train(model, optimizer_for(model, lr), data, np.zeros(len(target), np.float32), target.astype(np.float32), epochs=epochs,
                 minibatch=minibatch, value_coef=1.0, entropy_coef=0.0, target_kl=0.0, seed=seed, progress=progress,
                 teacher=reference, teacher_coef=kl_coef, processes=processes, symmetry=symmetry)


def optimizer_for(model, lr):
    return torch.optim.Adam(model.parameters(), lr=lr, eps=1e-5)
