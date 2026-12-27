#!/usr/bin/env python3
"""Low-level GSUB table builder using fontTools otTables directly."""
import sys

from fontTools.ttLib.tables import otTables as ot


def make_gsub(features_lookups):
    """
    features_lookups: list of (feature_tag, [lookup_index, ...]) pairs.
    Returns an ot.GSUB object (not yet wrapped in table_G_S_U_B_).
    Call attach_gsub(font, gsub) to attach.
    """
    gsub = ot.GSUB()
    gsub.Version = 0x00010000

    # ScriptList: DFLT + latn, both pointing to all features
    feat_indices = list(range(len(features_lookups)))

    def make_script(feat_idxs):
        s = ot.Script()
        ls = ot.DefaultLangSys()
        ls.ReqFeatureIndex = 0xFFFF
        ls.FeatureIndex = feat_idxs
        ls.FeatureCount = len(feat_idxs)
        s.DefaultLangSys = ls
        s.LangSysCount = 0
        s.LangSysRecord = []
        return s

    sl = ot.ScriptList()
    sl.ScriptRecord = []
    for tag in ("DFLT", "latn"):
        sr = ot.ScriptRecord()
        sr.ScriptTag = tag
        sr.Script = make_script(feat_indices)
        sl.ScriptRecord.append(sr)
    sl.ScriptCount = len(sl.ScriptRecord)
    gsub.ScriptList = sl

    # FeatureList
    fl = ot.FeatureList()
    fl.FeatureRecord = []
    for tag, lkp_idxs in features_lookups:
        feat = ot.Feature()
        feat.LookupListIndex = lkp_idxs
        feat.LookupCount = len(lkp_idxs)
        fr = ot.FeatureRecord()
        fr.FeatureTag = tag
        fr.Feature = feat
        fl.FeatureRecord.append(fr)
    fl.FeatureCount = len(fl.FeatureRecord)
    gsub.FeatureList = fl

    return gsub


def finish_gsub(gsub, all_lookups):
    """Attach LookupList to gsub and return it."""
    ll = ot.LookupList()
    ll.Lookup = all_lookups
    ll.LookupCount = len(all_lookups)
    gsub.LookupList = ll
    return gsub


def single_subst(mapping):
    """Return a Lookup (type 1) that substitutes glyphs per mapping dict."""
    lkp = ot.Lookup()
    lkp.LookupType = 1
    lkp.LookupFlag = 0
    sub = ot.SingleSubst()
    sub.Format = 2
    sub.mapping = dict(mapping)
    lkp.SubTable = [sub]
    lkp.SubTableCount = 1
    return lkp


def coverage(glyphs):
    cov = ot.Coverage()
    cov.Format = 1
    cov.glyphs = list(glyphs)
    return cov


def chain_context_subst_f3(input_coverages, subst_records,
                            backtrack=None, lookahead=None):
    """
    ChainContextSubst Format 3.
    input_coverages: list of Coverage objects (len = InputGlyphCount)
    subst_records: list of (sequence_index, lookup_list_index) tuples
    Returns a Lookup (type 6).
    """
    lkp = ot.Lookup()
    lkp.LookupType = 6
    lkp.LookupFlag = 0

    sub = ot.ChainContextSubst()
    sub.Format = 3

    sub.BacktrackGlyphCount = len(backtrack) if backtrack else 0
    sub.BacktrackCoverage = list(backtrack) if backtrack else []

    sub.InputGlyphCount = len(input_coverages)
    sub.InputCoverage = list(input_coverages)

    sub.LookAheadGlyphCount = len(lookahead) if lookahead else 0
    sub.LookAheadCoverage = list(lookahead) if lookahead else []

    recs = []
    for seq_idx, lkp_idx in subst_records:
        r = ot.SubstLookupRecord()
        r.SequenceIndex = seq_idx
        r.LookupListIndex = lkp_idx
        recs.append(r)
    sub.SubstCount = len(recs)
    sub.SubstLookupRecord = recs

    lkp.SubTable = [sub]
    lkp.SubTableCount = 1
    return lkp
