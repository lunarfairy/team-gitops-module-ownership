"""Revision statistics for Study 2: one shared bootstrap per analysis population.
For a population of n repositories (sorted by full_name), ONE index matrix of B=2000 resamples is drawn with
numpy.random.default_rng(SEED).integers(0, n, (B, n)); every repository-level and pooled module-level statistic of
that population is evaluated on this same matrix (percentile 95% CIs). Missing values (a measure undefined for a
repository) are skipped within each resample, so each measure keeps its own denominator."""
import numpy as np, pandas as pd

B = 2000
SEED = 20261104

def boot_idx(n, b=B, seed=SEED):
    return np.random.default_rng(seed).integers(0, n, (b, n))

def ci(point, bs):
    bs = np.asarray(bs, float); bs = bs[~np.isnan(bs)]
    if not len(bs): return (point, np.nan, np.nan)
    return (float(point), float(np.percentile(bs, 2.5)), float(np.percentile(bs, 97.5)))

def boot_mean(v, idx):
    v = np.asarray(v, float); ok = ~np.isnan(v)
    if ok.sum() == 0: return (np.nan, np.nan, np.nan, 0)
    s = np.where(ok, v, 0.0)[idx].sum(1); c = ok[idx].sum(1)
    with np.errstate(invalid="ignore", divide="ignore"): bs = s / c
    return ci(np.nanmean(v), bs) + (int(ok.sum()),)

def boot_median(v, idx):
    v = np.asarray(v, float); ok = ~np.isnan(v)
    if ok.sum() == 0: return (np.nan, np.nan, np.nan, 0)
    bs = np.nanmedian(np.where(ok, v, np.nan)[idx], axis=1)
    return ci(np.nanmedian(v), bs) + (int(ok.sum()),)

def boot_ratio(num, den, idx):
    """Pooled ratio sum(num)/sum(den) with repositories as resampling clusters."""
    num = np.asarray(num, float); den = np.asarray(den, float)
    bs = num[idx].sum(1) / np.where(den[idx].sum(1) > 0, den[idx].sum(1), np.nan)
    return ci(num.sum() / den.sum() if den.sum() else np.nan, bs) + (int(den.sum()),)

def fmt(t, d=2):
    p, lo, hi = t[:3]
    if p is None or (isinstance(p, float) and np.isnan(p)): return "n/a"
    return f"{p:.{d}f} [{lo:.{d}f}, {hi:.{d}f}]"
