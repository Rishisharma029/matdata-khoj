"""Smart cross-script (Hindi <-> English/Hinglish), phonetic, fuzzy & EPIC search engine."""

from __future__ import annotations

import time
from typing import Any, Dict, Iterable, List, Optional, Tuple

from app.database import load_candidate_voters, voter_row_to_dict
from app.hindi_nlp import (
    devanagari_to_latin,
    epic_fuzzy_key,
    has_devanagari,
    levenshtein_distance,
    looks_like_epic_query,
    normalize_digits,
    normalize_epic,
    normalize_hindi,
    phonetic_key,
    phonetic_word_key,
    similarity_ratio,
    soft_phonetic_word,
)

FUZZY_THRESHOLDS = {
    "strict": 90.0,
    "balanced": 76.0,
    "broad": 60.0,
}


def _score_token_pair(q_tok_lat: str, q_tok_ph: str, c_tok_lat: str, c_tok_ph: str) -> Tuple[float, str]:
    """Score a single query token against a candidate token (already Latin + phonetic)."""
    if not q_tok_lat or not c_tok_lat:
        return 0.0, ""
    if q_tok_lat == c_tok_lat:
        return 100.0, "exact"
    # Forward prefix ONLY: typing "ram" matches "ramesh", but typing "ramesh" must NOT falsely score 92 on "ram"!
    if len(q_tok_lat) >= 2 and c_tok_lat.startswith(q_tok_lat):
        ratio = len(q_tok_lat) / max(len(c_tok_lat), 1)
        if ratio >= 0.6:
            return 92.0, "prefix"
        return 82.0, "prefix"
    if q_tok_ph and c_tok_ph:
        if q_tok_ph == c_tok_ph:
            return 93.0, "phonetic"
        # Soft Hindi sound swaps (v/b, m/n)
        sq, sc = soft_phonetic_word(q_tok_ph), soft_phonetic_word(c_tok_ph)
        if sq == sc:
            return 89.0, "phonetic"
        if len(sq) >= 3 and len(sc) >= 3:
            ph_sim = similarity_ratio(sq, sc)
            if ph_sim >= 78:
                return ph_sim * 0.90, "fuzzy"

    # Raw Latin Levenshtein similarity (catches typos like 'ramsh' -> 'ramesh', 'rames' -> 'ramesh')
    max_d = 1 if len(q_tok_lat) <= 5 else 2
    if abs(len(q_tok_lat) - len(c_tok_lat)) <= max_d:
        dist = levenshtein_distance(q_tok_lat, c_tok_lat, max_dist=max_d)
        if dist <= max_d:
            sim = (1.0 - dist / max(len(q_tok_lat), len(c_tok_lat))) * 100.0
            if sim >= 68.0:
                return sim * 0.95, "fuzzy"

    return 0.0, ""


def _score_phrase(
    q_norm: str,
    q_lat: str,
    q_tokens_lat: List[str],
    q_tokens_ph: List[str],
    c_norm: str,
    c_lat: str,
    c_ph: str,
    q_is_dev: bool,
) -> Tuple[float, str]:
    """Score query phrase against a candidate name/relative field."""
    if not c_norm and not c_lat:
        return 0.0, ""

    # Exact native Devanagari match
    if q_is_dev and q_norm:
        if q_norm == c_norm:
            return 100.0, "Exact Hindi"
        if c_norm.startswith(q_norm):
            return 96.0, "Prefix Hindi"
        if q_norm in c_norm:
            return 92.0, "Partial Hindi"

    # Exact transliterated Latin match
    if q_lat and c_lat:
        if q_lat == c_lat:
            return 98.0, "Exact Match" if not q_is_dev else "Transliterated"
        if c_lat.startswith(q_lat):
            return 93.0, "Prefix Match"
        if q_lat in c_lat:
            return 89.0, "Substring Match"

    if not q_tokens_lat:
        return 0.0, ""

    c_tokens_lat = c_lat.split() if c_lat else []
    c_tokens_ph = c_ph.split() if c_ph else []
    if not c_tokens_lat:
        return 0.0, ""

    # Match each query token to its best candidate token (order-independent!)
    total = 0.0
    matched = 0
    kinds = set()
    used_idx = set()

    for qt_l, qt_p in zip(q_tokens_lat, q_tokens_ph):
        best_s = 0.0
        best_k = ""
        best_j = -1
        for j, ct_l in enumerate(c_tokens_lat):
            if j in used_idx:
                continue
            ct_p = c_tokens_ph[j] if j < len(c_tokens_ph) else ""
            s, k = _score_token_pair(qt_l, qt_p, ct_l, ct_p)
            if s > best_s:
                best_s = s
                best_k = k
                best_j = j
        if best_s >= 58.0:
            total += best_s
            matched += 1
            kinds.add(best_k)
            if best_j >= 0:
                used_idx.add(best_j)

    if matched == 0:
        return 0.0, ""

    coverage = matched / len(q_tokens_lat)
    avg = total / len(q_tokens_lat)
    # Small bonus if all tokens match exactly/phonetically
    if coverage == 1.0:
        score = min(96.0, avg * 0.99)
    else:
        score = avg * (0.55 + 0.45 * coverage)

    if kinds == {"exact"} and coverage == 1.0:
        label = "Exact Tokens"
    elif "phonetic" in kinds:
        label = "Phonetic"
    elif "prefix" in kinds:
        label = "Prefix"
    else:
        label = "Fuzzy"
    return score, label


def _score_epic(q_epic: str, q_epic_fz: str, c_epic_norm: str, c_epic_fz: str, allow_2_typos: bool = False) -> Tuple[float, str]:
    if not q_epic or not c_epic_norm:
        return 0.0, ""
    if q_epic == c_epic_norm:
        return 100.0, "Exact EPIC"
    if q_epic_fz == c_epic_fz:
        return 96.0, "EPIC (OCR Match)"
    if len(q_epic) >= 5 and (q_epic in c_epic_norm or q_epic_fz in c_epic_fz):
        return (92.0 if c_epic_norm.endswith(q_epic) else 89.0), "Partial EPIC"
    max_d = 2 if allow_2_typos else 1
    if abs(len(q_epic_fz) - len(c_epic_fz)) <= max_d and len(q_epic_fz) >= 7:
        dist = levenshtein_distance(q_epic_fz, c_epic_fz, max_dist=max_d)
        if dist == 1:
            return 86.0, "EPIC (1 char diff)"
        if allow_2_typos and dist == 2:
            return 74.0, "Fuzzy EPIC (2 typos)"
    return 0.0, ""


def search_voters(
    query: str = "",
    relative_query: str = "",
    mode: str = "smart",
    doc_ids: Optional[Iterable[int]] = None,
    status: str = "all",
    reason_filter: str = "",
    gender: str = "all",
    age_min: Optional[int] = None,
    age_max: Optional[int] = None,
    fuzzy_level: str = "balanced",
    limit: int = 250,
    sort_by: str = "relevance",
) -> Dict[str, Any]:
    """Execute instant smart search across all uploaded electoral roll PDFs."""
    t0 = time.perf_counter()
    q_raw = (query or "").strip()
    rel_raw = (relative_query or "").strip()
    reason_low = (reason_filter or "").strip().lower()
    min_score = FUZZY_THRESHOLDS.get(fuzzy_level, 68.0)

    candidates = load_candidate_voters(
        doc_ids=doc_ids,
        status=status,
        gender=gender,
        age_min=age_min,
        age_max=age_max,
    )
    if reason_low:
        candidates = [
            r for r in candidates
            if reason_low in (r["deletion_reason"] or "").lower()
            or reason_low in (r["deletion_signals_json"] or "").lower()
        ]

    # Empty query: return filtered browse list (e.g. "All Deleted Voters")
    if not q_raw and not rel_raw:
        items = []
        for row in candidates[:limit]:
            d = voter_row_to_dict(row)
            d["score"] = 100.0
            d["match_type"] = "Filter"
            d["matched_fields"] = []
            items.append(d)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        return {
            "query": q_raw,
            "total_matches": len(candidates),
            "deleted_matches": sum(1 for r in candidates if r["status"] == "deleted"),
            "active_matches": sum(1 for r in candidates if r["status"] == "active"),
            "modified_matches": sum(1 for r in candidates if r["status"] == "modified"),
            "returned": len(items),
            "took_ms": round(elapsed_ms, 1),
            "detected_mode": "browse",
            "transliterated_query": "",
            "results": items,
        }

    # Prepare query representations once
    q_is_dev = has_devanagari(q_raw)
    q_norm = normalize_hindi(q_raw)
    q_lat = devanagari_to_latin(q_raw)
    q_tok_lat = q_lat.split()
    q_tok_ph = [phonetic_word_key(t) for t in q_tok_lat]
    q_epic = normalize_epic(q_raw)
    q_epic_fz = epic_fuzzy_key(q_raw)
    q_house = normalize_digits(q_raw).strip().lower()

    auto_epic = mode == "smart" and looks_like_epic_query(q_raw)
    effective_mode = "epic" if auto_epic else mode

    # Optional secondary relative filter (huge accuracy boost!)
    r_is_dev = has_devanagari(rel_raw)
    r_norm = normalize_hindi(rel_raw)
    r_lat = devanagari_to_latin(rel_raw)
    r_tok_lat = r_lat.split()
    r_tok_ph = [phonetic_word_key(t) for t in r_tok_lat]

    scored: List[Tuple[float, Any, str, List[str]]] = []

    for row in candidates:
        best_score = 0.0
        match_type = ""
        matched_fields: List[str] = []

        if q_raw:
            if effective_mode == "exact":
                c_name_n = row["name_norm"] or ""
                c_rel_n = row["relative_norm"] or ""
                c_epic_n = row["epic_norm"] or ""
                if q_norm and (q_norm == c_name_n or q_norm in c_name_n):
                    best_score, match_type = (100.0 if q_norm == c_name_n else 94.0), "Exact Name"
                    matched_fields.append("name")
                elif q_epic and q_epic in c_epic_n:
                    best_score, match_type = 100.0, "Exact EPIC"
                    matched_fields.append("epic")
                elif q_norm and q_norm in c_rel_n:
                    best_score, match_type = 88.0, "Exact Relative"
                    matched_fields.append("relative")
                elif q_norm and q_norm in (row["raw_norm"] or ""):
                    best_score, match_type = 82.0, "Exact Text"
                    matched_fields.append("raw")

            elif effective_mode == "epic":
                allow_2 = fuzzy_level == "broad"
                s, lbl = _score_epic(q_epic, q_epic_fz, row["epic_norm"] or "", row["epic_fuzzy"] or "", allow_2_typos=allow_2)
                epic_min = 95.0 if fuzzy_level == "strict" else (72.0 if allow_2 else 85.0)
                if s >= epic_min:
                    best_score, match_type = s, lbl
                    matched_fields.append("epic")

            elif effective_mode == "house":
                ch = (row["house_no"] or "").strip().lower()
                if ch and (ch == q_house or ch.startswith(q_house + "/") or ch.startswith(q_house + "-")):
                    best_score, match_type = 100.0 if ch == q_house else 92.0, "House No"
                    matched_fields.append("house")

            elif effective_mode == "serial":
                cs = (row["serial_no"] or "").strip()
                if cs == normalize_digits(q_raw).strip():
                    best_score, match_type = 100.0, "Serial No"
                    matched_fields.append("serial")

            elif effective_mode == "relative":
                s, lbl = _score_phrase(
                    q_norm, q_lat, q_tok_lat, q_tok_ph,
                    row["relative_norm"] or "", row["relative_latin"] or "",
                    row["relative_phonetic"] or "", q_is_dev,
                )
                if s >= min_score:
                    best_score, match_type = s, f"Relative ({lbl})"
                    matched_fields.append("relative")

            else:  # "smart" — checks EPIC, Name, Relative, House, Serial, and Raw fallback!
                # 1. Name
                ns, nlbl = _score_phrase(
                    q_norm, q_lat, q_tok_lat, q_tok_ph,
                    row["name_norm"] or "", row["name_latin"] or "",
                    row["name_phonetic"] or "", q_is_dev,
                )
                if ns >= min_score:
                    best_score, match_type = ns, nlbl
                    matched_fields.append("name")

                # 2. Relative name
                rs, rlbl = _score_phrase(
                    q_norm, q_lat, q_tok_lat, q_tok_ph,
                    row["relative_norm"] or "", row["relative_latin"] or "",
                    row["relative_phonetic"] or "", q_is_dev,
                )
                if rs >= min_score:
                    # Slightly lower than voter's own name for same raw score
                    adj_rs = rs * 0.91
                    matched_fields.append("relative")
                    if adj_rs > best_score:
                        best_score, match_type = adj_rs, f"Relative ({rlbl})"

                # 3. EPIC substring/fuzzy (if query has digits)
                if any(ch.isdigit() for ch in q_epic) and len(q_epic) >= 5:
                    es, elbl = _score_epic(
                        q_epic, q_epic_fz, row["epic_norm"] or "", row["epic_fuzzy"] or "",
                        allow_2_typos=(fuzzy_level == "broad"),
                    )
                    if es >= 85.0:
                        matched_fields.append("epic")
                        if es > best_score:
                            best_score, match_type = es, elbl

                # 4. Combined Name + Relative multi-word query (strictly lower priority than voter's own name!)
                if len(q_tok_lat) >= 2 and best_score < 84.0:
                    combo_norm = f"{row['name_norm']} {row['relative_norm']}".strip()
                    combo_lat = f"{row['name_latin']} {row['relative_latin']}".strip()
                    combo_ph = f"{row['name_phonetic']} {row['relative_phonetic']}".strip()
                    cs, clbl = _score_phrase(
                        q_norm, q_lat, q_tok_lat, q_tok_ph,
                        combo_norm, combo_lat, combo_ph, q_is_dev,
                    )
                    if cs >= max(min_score + 10.0, 86.0) and cs * 0.78 > best_score:
                        best_score, match_type = cs * 0.78, f"Name + Relative ({clbl})"
                        if "name" not in matched_fields:
                            matched_fields.append("name")
                        if "relative" not in matched_fields:
                            matched_fields.append("relative")

                # 5. Serial / House exact quick match (short numeric query)
                if best_score < 70.0 and q_house and len(q_house) <= 8:
                    if (row["serial_no"] or "").strip() == q_house:
                        best_score, match_type = 88.0, "Serial No"
                        matched_fields.append("serial")
                    elif (row["house_no"] or "").strip().lower() == q_house:
                        best_score, match_type = 84.0, "House No"
                        matched_fields.append("house")

                # 6. Raw text safety net (in case PDF parsing missed field label!)
                if best_score < min_score and q_norm:
                    raw_n = row["raw_norm"] or ""
                    raw_l = row["raw_latin"] or ""
                    if q_is_dev and q_norm in raw_n:
                        best_score, match_type = 78.0, "Raw Text (Hindi)"
                        matched_fields.append("raw")
                    elif q_lat and len(q_lat) >= 3 and q_lat in raw_l:
                        best_score, match_type = 75.0, "Raw Text"
                        matched_fields.append("raw")

            if best_score < (min_score if effective_mode != "epic" else 70.0):
                continue

        # Secondary relative-name filter (AND condition)
        if rel_raw:
            rs, rlbl = _score_phrase(
                r_norm, r_lat, r_tok_lat, r_tok_ph,
                row["relative_norm"] or "", row["relative_latin"] or "",
                row["relative_phonetic"] or "", r_is_dev,
            )
            if rs < max(min_score - 4.0, 58.0):
                continue
            if "relative" not in matched_fields:
                matched_fields.append("relative")
            if q_raw:
                best_score = min(100.0, best_score * 0.65 + rs * 0.35 + 4.0)
                match_type = f"{match_type} + Relative"
            else:
                best_score, match_type = rs, f"Relative ({rlbl})"

        scored.append((round(best_score, 1), row, match_type, matched_fields))

    # For EPIC searches, suppress unrelated 1-2 digit different EPICs when an exact/OCR match exists!
    if effective_mode == "epic" and scored:
        top_score = max(x[0] for x in scored)
        if top_score >= 95.0:
            scored = [x for x in scored if x[0] >= 95.0]

    # Sort results
    if sort_by == "name":
        scored.sort(key=lambda x: (x[1]["voter_name"] or "", -x[0]))
    elif sort_by == "page":
        scored.sort(key=lambda x: (x[1]["doc_id"], x[1]["page_number"], x[1]["card_index"]))
    elif sort_by == "status_deleted":
        scored.sort(key=lambda x: (0 if x[1]["status"] == "deleted" else 1, -x[0]))
    else:
        scored.sort(key=lambda x: (-x[0], 0 if x[1]["status"] == "active" else 1, x[1]["doc_id"], x[1]["page_number"]))

    deleted_m = sum(1 for _, r, _, _ in scored if r["status"] == "deleted")
    active_m = sum(1 for _, r, _, _ in scored if r["status"] == "active")
    modified_m = sum(1 for _, r, _, _ in scored if r["status"] == "modified")

    top_items = []
    for s, row, mtype, mfields in scored[:limit]:
        d = voter_row_to_dict(row)
        d["score"] = s
        d["match_type"] = mtype
        d["matched_fields"] = mfields
        top_items.append(d)

    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    return {
        "query": q_raw,
        "relative_query": rel_raw,
        "total_matches": len(scored),
        "deleted_matches": deleted_m,
        "active_matches": active_m,
        "modified_matches": modified_m,
        "returned": len(top_items),
        "took_ms": round(elapsed_ms, 1),
        "detected_mode": effective_mode,
        "transliterated_query": q_lat if q_is_dev else "",
        "results": top_items,
    }


def bulk_search(
    entries: List[Dict[str, str]],
    fuzzy_level: str = "balanced",
    doc_ids: Optional[Iterable[int]] = None,
    max_per_entry: int = 5,
) -> Dict[str, Any]:
    """Run batch lookup across all PDFs for up to 500 names/EPICs at once."""
    t0 = time.perf_counter()
    results: List[Dict[str, Any]] = []
    summary = {
        "total": 0,
        "found_active": 0,
        "found_deleted": 0,
        "found_both": 0,
        "not_found": 0,
    }

    for entry in entries[:500]:
        q = (entry.get("query") or "").strip()
        rel = (entry.get("relative") or "").strip()
        if not q and not rel:
            continue
        summary["total"] += 1
        res = search_voters(
            query=q,
            relative_query=rel,
            mode="smart",
            doc_ids=doc_ids,
            fuzzy_level=fuzzy_level,
            limit=max_per_entry,
        )
        matches = res["results"]
        if not matches:
            outcome = "NOT_FOUND"
            summary["not_found"] += 1
        else:
            has_act = any(m["status"] != "deleted" for m in matches)
            has_del = any(m["status"] == "deleted" for m in matches)
            if has_act and has_del:
                outcome = "FOUND_BOTH"
                summary["found_both"] += 1
            elif has_del:
                outcome = "FOUND_DELETED"
                summary["found_deleted"] += 1
            else:
                outcome = "FOUND_ACTIVE"
                summary["found_active"] += 1

        results.append({
            "query": q,
            "relative": rel,
            "outcome": outcome,
            "match_count": res["total_matches"],
            "deleted_count": res["deleted_matches"],
            "top_matches": matches,
        })

    return {
        "summary": summary,
        "took_ms": round((time.perf_counter() - t0) * 1000.0, 1),
        "items": results,
    }
