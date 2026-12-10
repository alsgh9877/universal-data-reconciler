"""Universal Data Reconciler core engine (read-only, streaming-friendly).

Supports:
- Primary / composite keys + custom matcher
- Fuzzy key matching separated into confirmed matches vs reviewable candidates
- Many-to-many (M:N) key ambiguity detection
- Value state distinction (ACTUAL_ZERO vs EMPTY_STRING vs NULL vs UNCOLLECTED)
- Group-by count & sum reconciliation
- Exact cell/row source pointers and non-destructive patch previews
"""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

from .loaders import SchemaValidationError, apply_column_mapping, iter_source_rows
from collections import Counter
from difflib import SequenceMatcher

from .matching import build_composite_key, compare_values, convert_unit, fuzzy_similarity, has_numeric_token_conflict, normalized_fuzzy_string, numeric_tokens, parse_numeric
from .models import (
    Discrepancy,
    DiscrepancyType,
    PatchPreviewItem,
    ReconcileConfig,
    SourceLocation,
)

RowEntry = tuple[dict[str, Any], dict[str, str], SourceLocation, dict[str, str], dict[str, Any], dict[str, Any]]


def _validate_key_columns(canon_row: dict[str, Any], key_fields: list[str], side: str, loc: SourceLocation) -> None:
    missing = [k for k in key_fields if k not in canon_row]
    if missing:
        raise SchemaValidationError(
            f"{side} 데이터셋({loc.format_pointer()})에 필수 키 열이 없습니다: {missing}"
        )


def _accumulate_groups(
    group_acc: dict[tuple[Any, ...], dict[str, Any]],
    canon_row: dict[str, Any],
    *,
    group_by: list[str],
    sum_fields: list[str],
    unit_rules: dict[str, Any],
    side_unit_attr: str,
) -> None:
    g_key = tuple(str(canon_row.get(g) or "") for g in group_by) if group_by else ("__ALL__",)
    bucket = group_acc.setdefault(g_key, {"count": 0, "sums": {sf: 0.0 for sf in sum_fields}})
    bucket["count"] += 1
    for sf in sum_fields:
        num = parse_numeric(canon_row.get(sf))
        if num is not None:
            ur = unit_rules.get(sf)
            if ur is not None:
                from_u = getattr(ur, side_unit_attr)
                num = convert_unit(num, from_u, ur.target_unit)
            bucket["sums"][sf] = round(bucket["sums"][sf] + num, 6)


class UniversalReconciler:
    """Read-only reconciler supporting Excel, CSV, JSON/JSONL, SQLite, and in-memory datasets."""

    SCHEMA_VERSION = "1.1.0"

    def reconcile(
        self,
        left: str | Path | list[dict[str, Any]],
        right: str | Path | list[dict[str, Any]],
        config: ReconcileConfig,
        *,
        left_options: dict[str, Any] | None = None,
        right_options: dict[str, Any] | None = None,
        mode: str = "reconcile",  # "reconcile" | "before_after"
    ) -> dict[str, Any]:
        if not config.key_fields:
            raise SchemaValidationError("최소 1개 이상의 key_fields가 필요합니다.")

        l_opts = dict(left_options or {})
        r_opts = dict(right_options or {})
        left_side = "before" if mode == "before_after" else "left"
        right_side = "after" if mode == "before_after" else "right"

        source_paths: list[str] = []
        for src in (left, right):
            if isinstance(src, (str, Path)):
                source_paths.append(str(Path(src).resolve()))

        # 1. Stream & index left rows by composite key (preserving duplicates for M:N check)
        left_groups: dict[tuple[Any, ...], list[RowEntry]] = {}
        left_group_agg: dict[tuple[Any, ...], dict[str, Any]] = {}
        left_count = 0

        for raw_row, base_loc, cell_map in iter_source_rows(left, side=left_side, chunk_size=config.chunk_size, **l_opts):
            left_count += 1
            canon_row, col_map = apply_column_mapping(raw_row, config.left_mapping)
            if config.require_key_columns and left_count == 1:
                _validate_key_columns(canon_row, config.key_fields, left_side, base_loc)
            k_tuple, k_dict = build_composite_key(
                canon_row, config.key_fields, field_types=config.field_types, default_tz=config.default_timezone
            )
            left_groups.setdefault(k_tuple, []).append((canon_row, col_map, base_loc, cell_map, k_dict, raw_row))
            if config.group_by_fields or config.sum_fields:
                _accumulate_groups(
                    left_group_agg,
                    canon_row,
                    group_by=config.group_by_fields,
                    sum_fields=config.sum_fields,
                    unit_rules=config.unit_rules,
                    side_unit_attr="left_unit",
                )

        # 2. Left duplicate discrepancies (emitted up front, same objects as before)
        discrepancies: list[Discrepancy] = []
        patch_preview: list[PatchPreviewItem] = []

        exact_matched_rows = 0
        fuzzy_confirmed_rows = 0
        fuzzy_candidate_rows = 0
        custom_matched_rows = 0
        ambiguous_m2n_keys = 0
        ambiguous_cardinality_keys = 0
        ambiguous_fuzzy_matches = 0
        unchanged_rows = 0
        left_dup_count = 0
        right_dup_count = 0

        matched_left_keys: set[tuple[Any, ...]] = set()
        matched_right_keys: set[tuple[Any, ...]] = set()

        for k_tuple, l_entries in left_groups.items():
            if len(l_entries) > 1:
                left_dup_count += len(l_entries) - 1
                first_loc = l_entries[0][2]
                for dup_idx, ent in enumerate(l_entries[1:], start=2):
                    discrepancies.append(
                        Discrepancy(
                            discrepancy_id=f"dup-left-{ent[2].row_ref}-{dup_idx}",
                            discrepancy_type=DiscrepancyType.DUPLICATE_KEY_LEFT,
                            key=ent[4],
                            field_name=None,
                            left_value=ent[4],
                            right_value=None,
                            normalized_left=list(k_tuple),
                            normalized_right=None,
                            left_state=None,
                            right_state=None,
                            delta=None,
                            match_status="ambiguous",
                            match_score=1.0,
                            left_location=ent[2],
                            right_location=first_loc,
                            rationale=f"좌측({left_side})에 동일 키({ent[4]})가 {len(l_entries)}건 중복 존재합니다 (선행: {first_loc.format_pointer()}).",
                            raw_left_row=ent[5],
                        )
                    )

        # 3. Stream right rows: duplicate detection + exact compare on the fly.
        #    Only unmatched right entries are retained (custom/fuzzy/missing steps).
        right_group_agg: dict[tuple[Any, ...], dict[str, Any]] = {}
        right_count = 0
        seen_right_counts: dict[tuple[Any, ...], int] = {}
        right_dup_locs: dict[tuple[Any, ...], list[SourceLocation]] = {}
        right_first_locs: dict[tuple[Any, ...], SourceLocation] = {}
        unmatched_right: list[tuple[tuple[Any, ...], RowEntry]] = []

        for raw_row, base_loc, cell_map in iter_source_rows(right, side=right_side, chunk_size=config.chunk_size, **r_opts):
            right_count += 1
            canon_row, col_map = apply_column_mapping(raw_row, config.right_mapping)
            if config.require_key_columns and right_count == 1:
                _validate_key_columns(canon_row, config.key_fields, right_side, base_loc)
            k_tuple, k_dict = build_composite_key(
                canon_row, config.key_fields, field_types=config.field_types, default_tz=config.default_timezone
            )
            entry: RowEntry = (canon_row, col_map, base_loc, cell_map, k_dict, raw_row)
            if config.group_by_fields or config.sum_fields:
                _accumulate_groups(
                    right_group_agg,
                    canon_row,
                    group_by=config.group_by_fields,
                    sum_fields=config.sum_fields,
                    unit_rules=config.unit_rules,
                    side_unit_attr="right_unit",
                )
            cnt = seen_right_counts.get(k_tuple, 0) + 1
            seen_right_counts[k_tuple] = cnt
            if cnt == 1:
                right_first_locs[k_tuple] = base_loc
            else:
                right_dup_count += 1
                right_dup_locs.setdefault(k_tuple, [right_first_locs[k_tuple]]).append(base_loc)
                discrepancies.append(
                    Discrepancy(
                        discrepancy_id=f"dup-right-{base_loc.row_ref}-{cnt}",
                        discrepancy_type=DiscrepancyType.DUPLICATE_KEY_RIGHT,
                        key=k_dict,
                        field_name=None,
                        left_value=None,
                        right_value=k_dict,
                        normalized_left=None,
                        normalized_right=list(k_tuple),
                        left_state=None,
                        right_state=None,
                        delta=None,
                        match_status="ambiguous",
                        match_score=1.0,
                        left_location=right_first_locs[k_tuple],
                        right_location=base_loc,
                        rationale=f"우측({right_side})에 동일 키({k_dict})가 중복 존재합니다 (선행: {right_first_locs[k_tuple].format_pointer()}).",
                        raw_right_row=raw_row,
                    )
                )
                continue
            l_entries = left_groups.get(k_tuple)
            if l_entries:
                matched_left_keys.add(k_tuple)
                matched_right_keys.add(k_tuple)
                exact_matched_rows += 1
                row_diffs, row_patches = self._compare_matched_pair(
                    l_entries[0],
                    entry,
                    config=config,
                    match_status="exact_confirmed",
                    match_score=1.0,
                    mode=mode,
                )
                if not row_diffs:
                    unchanged_rows += 1
                discrepancies.extend(row_diffs)
                patch_preview.extend(row_patches)
            else:
                unmatched_right.append((k_tuple, entry))

        # 4. Cardinality ambiguity (1:N / N:1 / M:N) for matched keys duplicated on either side
        for ck in sorted(matched_left_keys, key=repr):
            l_cnt = len(left_groups[ck])
            r_cnt = seen_right_counts.get(ck, 1)
            if l_cnt <= 1 and r_cnt <= 1:
                continue
            ambiguous_cardinality_keys += 1
            if l_cnt > 1 and r_cnt > 1:
                ambiguous_m2n_keys += 1
                ctype = DiscrepancyType.MANY_TO_MANY_AMBIGUITY
                label = f"다대다(M:N, {l_cnt}:{r_cnt})"
            elif l_cnt == 1:
                ctype = DiscrepancyType.ONE_TO_MANY_AMBIGUITY
                label = f"일대다(1:N, 1:{r_cnt})"
            else:
                ctype = DiscrepancyType.MANY_TO_ONE_AMBIGUITY
                label = f"다대일(N:1, {l_cnt}:1)"
            l_entries = left_groups[ck]
            r_ptrs = [loc.format_pointer() for loc in right_dup_locs.get(ck, [right_first_locs[ck]])]
            discrepancies.append(
                Discrepancy(
                    discrepancy_id=f"card-{ambiguous_cardinality_keys}",
                    discrepancy_type=ctype,
                    key=l_entries[0][4],
                    field_name=None,
                    left_value={"count": l_cnt, "locations": [e[2].format_pointer() for e in l_entries]},
                    right_value={"count": r_cnt, "locations": r_ptrs},
                    normalized_left=l_cnt,
                    normalized_right=r_cnt,
                    left_state=None,
                    right_state=None,
                    delta=float(r_cnt - l_cnt),
                    match_status="ambiguous",
                    match_score=1.0,
                    left_location=l_entries[0][2],
                    right_location=right_first_locs[ck],
                    rationale=(
                        f"키({l_entries[0][4]})에서 {label} 매칭 모호성이 발생했습니다. "
                        f"복합키 확장 또는 원문 수동 대조가 필요합니다."
                    ),
                    raw_left_row=l_entries[0][5],
                )
            )

        # 5. Custom matcher (optional user-defined matching rule) over unmatched right entries
        if config.custom_matcher and unmatched_right:
            still_right: list[tuple[tuple[Any, ...], RowEntry]] = []
            for rk, r_ent in unmatched_right:
                best_lk = None
                best_score = -1.0
                best_reason = ""
                for lk in left_groups:
                    if lk in matched_left_keys:
                        continue
                    ok, score, reason = config.custom_matcher(left_groups[lk][0][0], r_ent[0])
                    if ok and score > best_score:
                        best_lk = lk
                        best_score = score
                        best_reason = reason
                if best_lk is not None:
                    matched_left_keys.add(best_lk)
                    matched_right_keys.add(rk)
                    custom_matched_rows += 1
                    row_diffs, row_patches = self._compare_matched_pair(
                        left_groups[best_lk][0],
                        r_ent,
                        config=config,
                        match_status="custom_confirmed",
                        match_score=round(best_score, 4),
                        mode=mode,
                        extra_note=f"[사용자 매칭: {best_reason}] ",
                    )
                    if not row_diffs:
                        unchanged_rows += 1
                    discrepancies.extend(row_diffs)
                    patch_preview.extend(row_patches)
                else:
                    still_right.append((rk, r_ent))
            unmatched_right = still_right

        # 6. Fuzzy key matching: confirmed vs candidate band, numeric-token guard, tie ambiguity
        fuzzy_candidate_right_keys: set[tuple[Any, ...]] = set()
        fuzzy_candidate_left_keys: set[tuple[Any, ...]] = set()
        fuzzy_ambiguous_right_keys: set[tuple[Any, ...]] = set()
        fuzzy_ambiguous_left_keys: set[tuple[Any, ...]] = set()
        if config.fuzzy_key_fields and unmatched_right:
            exact_only = [f for f in config.key_fields if f not in config.fuzzy_key_fields]
            left_buckets: dict[tuple[Any, ...], list[tuple[Any, ...]]] = {}
            for lk in left_groups:
                if lk in matched_left_keys:
                    continue
                l_row = left_groups[lk][0][0]
                bk = build_composite_key(l_row, exact_only, field_types=config.field_types, default_tz=config.default_timezone)[0] if exact_only else ()
                left_buckets.setdefault(bk, []).append(lk)

            # [성능병목 수정 2026-12-10] 쌍별 정규화·ratio() 전수 계산을 사전 정규화 + 상한 필터로 교체.
            # 길이 상한과 문자 다중집합 상한은 실제 ratio의 상한이므로 후보 집합·점수는 기존과 동일하다.
            # 숫자 토큰 가드는 기존 순서 그대로 유지한다.
            left_norms: dict[tuple[Any, ...], tuple[str, ...]] = {
                lk: tuple(normalized_fuzzy_string(left_groups[lk][0][0].get(ff)) for ff in config.fuzzy_key_fields)
                for lk in left_groups
            }
            left_counts: dict[tuple[Any, ...], tuple[Counter, ...]] = {
                lk: tuple(Counter(s) for s in norms) for lk, norms in left_norms.items()
            }
            left_numtokens: dict[tuple[Any, ...], tuple[tuple[str, ...], ...]] = {
                lk: tuple(numeric_tokens(left_groups[lk][0][0].get(ff)) for ff in config.fuzzy_key_fields)
                for lk in left_groups
            }
            _cand_thr = config.fuzzy_candidate_threshold
            _n_ff = len(config.fuzzy_key_fields)
            for rk, r_ent in unmatched_right:
                bk = build_composite_key(r_ent[0], exact_only, field_types=config.field_types, default_tz=config.default_timezone)[0] if exact_only else ()
                r_norms = tuple(normalized_fuzzy_string(r_ent[0].get(ff)) for ff in config.fuzzy_key_fields)
                r_counts = tuple(Counter(s) for s in r_norms)
                r_numtokens = tuple(numeric_tokens(r_ent[0].get(ff)) for ff in config.fuzzy_key_fields)
                matchers = [SequenceMatcher(None, "", rs) for rs in r_norms]
                scored: list[tuple[float, tuple[Any, ...]]] = []
                for lk in left_buckets.get(bk, []):
                    if lk in matched_left_keys:
                        continue
                    l_row = left_groups[lk][0][0]
                    if any(lt and rt and lt != rt for lt, rt in zip(left_numtokens[lk], r_numtokens)):
                        continue
                    l_norms = left_norms[lk]
                    len_upper = 0.0
                    for ls, rs in zip(l_norms, r_norms):
                        if not ls and not rs:
                            len_upper += 1.0
                        elif ls and rs:
                            len_upper += 2.0 * min(len(ls), len(rs)) / (len(ls) + len(rs))
                    if len_upper / _n_ff < _cand_thr:
                        continue
                    quick_upper = 0.0
                    for lc, rc, ls, rs in zip(left_counts[lk], r_counts, l_norms, r_norms):
                        if not ls and not rs:
                            quick_upper += 1.0
                        elif ls and rs:
                            quick_upper += 2.0 * sum((lc & rc).values()) / (len(ls) + len(rs))
                    if quick_upper / _n_ff < _cand_thr:
                        continue
                    scores = []
                    for idx, (ls, rs) in enumerate(zip(l_norms, r_norms)):
                        if not ls and not rs:
                            scores.append(1.0)
                        elif not ls or not rs:
                            scores.append(0.0)
                        elif ls == rs:
                            scores.append(1.0)
                        else:
                            matchers[idx].set_seq1(ls)
                            scores.append(round(matchers[idx].ratio(), 4))
                    avg = round(sum(scores) / len(scores), 4)
                    if avg >= config.fuzzy_candidate_threshold:
                        scored.append((avg, lk))
                if not scored:
                    continue
                scored.sort(key=lambda x: x[0], reverse=True)
                top_score, top_lk = scored[0]
                is_ambiguous = len(scored) > 1 and (top_score - scored[1][0]) < config.fuzzy_ambiguity_margin

                if is_ambiguous:
                    ambiguous_fuzzy_matches += 1
                    fuzzy_ambiguous_right_keys.add(rk)
                    for _sc, _lk in scored[:3]:
                        fuzzy_ambiguous_left_keys.add(_lk)
                    discrepancies.append(
                        Discrepancy(
                            discrepancy_id=f"fuzzy-ambig-{ambiguous_fuzzy_matches}",
                            discrepancy_type=DiscrepancyType.FUZZY_MATCH_AMBIGUOUS,
                            key=r_ent[4],
                            field_name=",".join(config.fuzzy_key_fields),
                            left_value=[{"key": left_groups[_lk][0][4], "score": _sc} for _sc, _lk in scored[:3]],
                            right_value=r_ent[4],
                            normalized_left=[_sc for _sc, _lk in scored[:3]],
                            normalized_right=r_ent[4],
                            left_state=None,
                            right_state=None,
                            delta=round(top_score - scored[1][0], 4),
                            match_status="ambiguous",
                            match_score=top_score,
                            left_location=left_groups[top_lk][0][2],
                            right_location=r_ent[2],
                            rationale=(
                                f"유사키 매칭 모호성: 후보 {len(scored)}건이 근접 점수"
                                f"({top_score:.2%} vs {scored[1][0]:.2%})로 경합해 자동 확정을 보류했습니다."
                            ),
                            raw_right_row=r_ent[5],
                        )
                    )
                elif top_score >= config.fuzzy_confirm_threshold:
                    matched_left_keys.add(top_lk)
                    matched_right_keys.add(rk)
                    fuzzy_confirmed_rows += 1
                    row_diffs, row_patches = self._compare_matched_pair(
                        left_groups[top_lk][0],
                        r_ent,
                        config=config,
                        match_status="fuzzy_confirmed",
                        match_score=top_score,
                        mode=mode,
                        extra_note=f"[유사키 확정 {top_score:.2%}] ",
                    )
                    if not row_diffs:
                        unchanged_rows += 1
                    discrepancies.extend(row_diffs)
                    patch_preview.extend(row_patches)
                else:
                    fuzzy_candidate_rows += 1
                    fuzzy_candidate_right_keys.add(rk)
                    fuzzy_candidate_left_keys.add(top_lk)
                    l_ent = left_groups[top_lk][0]
                    discrepancies.append(
                        Discrepancy(
                            discrepancy_id=f"fuzzy-cand-{fuzzy_candidate_rows}",
                            discrepancy_type=DiscrepancyType.FUZZY_CANDIDATE,
                            key=l_ent[4],
                            field_name=",".join(config.fuzzy_key_fields),
                            left_value={f: l_ent[0].get(f) for f in config.fuzzy_key_fields},
                            right_value={f: r_ent[0].get(f) for f in config.fuzzy_key_fields},
                            normalized_left=list(top_lk),
                            normalized_right=list(rk),
                            left_state=None,
                            right_state=None,
                            delta=round(1.0 - top_score, 4),
                            match_status="fuzzy_candidate",
                            match_score=top_score,
                            left_location=l_ent[2],
                            right_location=r_ent[2],
                            rationale=f"유사키 매칭 후보(확정 임계치 {config.fuzzy_confirm_threshold:.0%} 미만, 유사도 {top_score:.2%}) — 확정 결과와 분리 표시됩니다. 수동 확인 후 매핑하세요.",
                            raw_left_row=l_ent[5],
                            raw_right_row=r_ent[5],
                        )
                    )

        # 7. Emit missing / added / removed for truly unmatched rows
        missing_in_right_count = 0
        for lk in left_groups:
            if lk in matched_left_keys or lk in fuzzy_candidate_left_keys or lk in fuzzy_ambiguous_left_keys:
                continue
            l_ent = left_groups[lk][0]
            missing_in_right_count += 1
            dtype = DiscrepancyType.REMOVED if mode == "before_after" else DiscrepancyType.MISSING_IN_RIGHT
            discrepancies.append(
                Discrepancy(
                    discrepancy_id=f"miss-r-{missing_in_right_count}",
                    discrepancy_type=dtype,
                    key=l_ent[4],
                    field_name=None,
                    left_value=l_ent[0],
                    right_value=None,
                    normalized_left=l_ent[4],
                    normalized_right=None,
                    left_state=None,
                    right_state=None,
                    delta=None,
                    match_status="unmatched",
                    match_score=0.0,
                    left_location=l_ent[2],
                    right_location=None,
                    rationale=(
                        f"변경 전(before) 키({l_ent[4]})가 변경 후(after)에서 삭제되었습니다."
                        if mode == "before_after"
                        else f"좌측 키({l_ent[4]})가 우측 데이터셋에 누락되어 있습니다."
                    ),
                    raw_left_row=l_ent[5],
                )
            )

        missing_in_left_count = 0
        for rk, r_ent in unmatched_right:
            if rk in matched_right_keys or rk in fuzzy_candidate_right_keys or rk in fuzzy_ambiguous_right_keys:
                continue
            missing_in_left_count += 1
            dtype = DiscrepancyType.ADDED if mode == "before_after" else DiscrepancyType.MISSING_IN_LEFT
            discrepancies.append(
                Discrepancy(
                    discrepancy_id=f"miss-l-{missing_in_left_count}",
                    discrepancy_type=dtype,
                    key=r_ent[4],
                    field_name=None,
                    left_value=None,
                    right_value=r_ent[0],
                    normalized_left=None,
                    normalized_right=r_ent[4],
                    left_state=None,
                    right_state=None,
                    delta=None,
                    match_status="unmatched",
                    match_score=0.0,
                    left_location=None,
                    right_location=r_ent[2],
                    rationale=(
                        f"변경 후(after)에 새 키({r_ent[4]})가 추가되었습니다."
                        if mode == "before_after"
                        else f"우측 키({r_ent[4]})가 좌측 데이터셋에 누락되어 있습니다."
                    ),
                    raw_right_row=r_ent[5],
                )
            )

        # 7. Group-by count & sum reconciliation
        group_summary: list[dict[str, Any]] = []
        if config.group_by_fields or config.sum_fields:
            all_gkeys = sorted(set(left_group_agg) | set(right_group_agg))
            for idx_g, gk in enumerate(all_gkeys, start=1):
                lg = left_group_agg.get(gk, {"count": 0, "sums": {sf: 0.0 for sf in config.sum_fields}})
                rg = right_group_agg.get(gk, {"count": 0, "sums": {sf: 0.0 for sf in config.sum_fields}})
                g_dict = (
                    {config.group_by_fields[i]: gk[i] for i in range(len(config.group_by_fields))}
                    if config.group_by_fields
                    else {"group": "ALL"}
                )
                count_diff = rg["count"] - lg["count"]
                sums_detail: dict[str, dict[str, float]] = {}
                has_mismatch = count_diff != 0
                for sf in config.sum_fields:
                    ls = lg["sums"].get(sf, 0.0)
                    rs = rg["sums"].get(sf, 0.0)
                    sd = round(rs - ls, 6)
                    tol = config.tolerances.get(sf, config.default_tolerance)
                    sums_detail[sf] = {"left": ls, "right": rs, "diff": sd}
                    if abs(sd) > tol.abs_tol:
                        has_mismatch = True

                group_summary.append({
                    "group": g_dict,
                    "left_count": lg["count"],
                    "right_count": rg["count"],
                    "count_diff": count_diff,
                    "sums": sums_detail,
                    "matched": not has_mismatch,
                })
                if has_mismatch:
                    discrepancies.append(
                        Discrepancy(
                            discrepancy_id=f"grp-diff-{idx_g}",
                            discrepancy_type=DiscrepancyType.GROUP_SUMMARY_MISMATCH,
                            key=g_dict,
                            field_name=",".join(config.sum_fields) or "count",
                            left_value={"count": lg["count"], "sums": lg["sums"]},
                            right_value={"count": rg["count"], "sums": rg["sums"]},
                            normalized_left=lg,
                            normalized_right=rg,
                            left_state=None,
                            right_state=None,
                            delta=float(count_diff),
                            match_status="aggregate",
                            match_score=1.0,
                            left_location=None,
                            right_location=None,
                            rationale=f"그룹({g_dict}) 합계·건수 불일치: 좌측 {lg['count']}건 vs 우측 {rg['count']}건, 합계={sums_detail}",
                        )
                    )

        by_type: dict[str, int] = {}
        for d in discrepancies:
            t = d.discrepancy_type.value
            by_type[t] = by_type.get(t, 0) + 1

        total_unique_keys = max(1, len(set(left_groups) | set(seen_right_counts)))
        confirmed_total = exact_matched_rows + fuzzy_confirmed_rows + custom_matched_rows
        match_rate_pct = round((unchanged_rows / total_unique_keys) * 100.0, 2)

        return {
            "schema_version": self.SCHEMA_VERSION,
            "mode": mode,
            "read_only": True,
            "originals_modified": False,
            "source_paths": source_paths,
            "summary": {
                "left_rows": left_count,
                "right_rows": right_count,
                "unique_keys_union": len(set(left_groups) | set(seen_right_counts)),
                "exact_matched_rows": exact_matched_rows,
                "fuzzy_confirmed_rows": fuzzy_confirmed_rows,
                "fuzzy_matched_rows": fuzzy_confirmed_rows,
                "fuzzy_candidate_rows": fuzzy_candidate_rows,
                "ambiguous_fuzzy_matches": ambiguous_fuzzy_matches,
                "custom_matched_rows": custom_matched_rows,
                "confirmed_matched_total": confirmed_total,
                "ambiguous_m2n_keys": ambiguous_m2n_keys,
                "ambiguous_cardinality_keys": ambiguous_cardinality_keys,
                "unchanged_rows": unchanged_rows,
                "match_rate_pct": match_rate_pct,
                "missing_in_right": missing_in_right_count,
                "missing_in_left": missing_in_left_count,
                "left_duplicates": left_dup_count,
                "right_duplicates": right_dup_count,
                "total_discrepancies": len(discrepancies),
                "discrepancies_by_type": by_type,
                "patch_preview_count": len(patch_preview),
            },
            "group_summary": group_summary,
            "discrepancies": [d.to_dict() for d in discrepancies],
            "patch_preview": [p.to_dict() for p in patch_preview],
        }

    def diff_before_after(
        self,
        before: str | Path | list[dict[str, Any]],
        after: str | Path | list[dict[str, Any]],
        config: ReconcileConfig,
        *,
        before_options: dict[str, Any] | None = None,
        after_options: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        return self.reconcile(
            before,
            after,
            config,
            left_options=before_options,
            right_options=after_options,
            mode="before_after",
        )

    def _compare_matched_pair(
        self,
        l_ent: RowEntry,
        r_ent: RowEntry,
        *,
        config: ReconcileConfig,
        match_status: str,
        match_score: float,
        mode: str,
        extra_note: str = "",
    ) -> tuple[list[Discrepancy], list[PatchPreviewItem]]:
        l_row, l_col_map, l_loc, l_cells, l_kdict, l_raw = l_ent
        r_row, r_col_map, r_loc, r_cells, _, r_raw = r_ent

        diffs: list[Discrepancy] = []
        patches: list[PatchPreviewItem] = []

        if config.compare_fields is not None:
            fields_to_check = config.compare_fields
        else:
            all_fields = set(l_row.keys()) | set(r_row.keys())
            fields_to_check = sorted(f for f in all_fields if f not in config.key_fields)

        for fname in fields_to_check:
            tol = config.tolerances.get(fname, config.default_tolerance)
            u_rule = config.unit_rules.get(fname)
            ftype = config.field_types.get(fname)
            lv = l_row.get(fname)
            rv = r_row.get(fname)

            dtype, nl, nr, l_state, r_state, delta, rationale = compare_values(
                fname,
                lv,
                rv,
                tol=tol,
                unit_rule=u_rule,
                field_type=ftype,
                default_tz=config.default_timezone,
                uncollected_tokens=config.uncollected_tokens,
                distinguish_null_and_empty=config.distinguish_null_and_empty,
            )
            if dtype is None:
                continue

            orig_l_col = l_col_map.get(fname, fname) if l_col_map else fname
            orig_r_col = r_col_map.get(fname, fname) if r_col_map else fname
            l_col_loc = replace(l_loc, column=orig_l_col, cell_ref=l_cells.get(orig_l_col, ""))
            r_col_loc = replace(r_loc, column=orig_r_col, cell_ref=r_cells.get(orig_r_col, ""))
            final_type = DiscrepancyType.MODIFIED if mode == "before_after" else dtype

            disc_id = f"diff-{l_loc.row_ref}-{r_loc.row_ref}-{fname}"
            diffs.append(
                Discrepancy(
                    discrepancy_id=disc_id,
                    discrepancy_type=final_type,
                    key=l_kdict,
                    field_name=fname,
                    left_value=lv,
                    right_value=rv,
                    normalized_left=nl,
                    normalized_right=nr,
                    left_state=l_state,
                    right_state=r_state,
                    delta=delta,
                    match_status=match_status,
                    match_score=match_score,
                    left_location=l_col_loc,
                    right_location=r_col_loc,
                    rationale=f"{extra_note}{rationale}",
                    raw_left_row=l_raw,
                    raw_right_row=r_raw,
                )
            )
            patches.append(
                PatchPreviewItem(
                    preview_id=f"patch-{disc_id}",
                    target_side=l_loc.side,
                    key=l_kdict,
                    field_name=fname,
                    current_value=lv,
                    proposed_value=nr if nr is not None else rv,
                    target_location=l_col_loc.format_pointer(),
                    reason=f"{extra_note}{rationale}",
                    approved=False,
                )
            )

        return diffs, patches
