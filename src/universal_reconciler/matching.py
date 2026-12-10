"""Composite key normalization, fuzzy matching, unit conversion, ValueState & typed comparators."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from difflib import SequenceMatcher
import math
import re
from typing import Any

from .models import DiscrepancyType, FieldTolerance, UnitRule, ValueState

KST = timezone(timedelta(hours=9))

_UNIT_FAMILIES: dict[str, tuple[str, Decimal]] = {
    "krw": ("krw", Decimal("1")),
    "won": ("krw", Decimal("1")),
    "원": ("krw", Decimal("1")),
    "thousand_krw": ("krw", Decimal("1000")),
    "천원": ("krw", Decimal("1000")),
    "man_krw": ("krw", Decimal("10000")),
    "만원": ("krw", Decimal("10000")),
    "usd": ("usd", Decimal("1")),
    "cents": ("usd", Decimal("0.01")),
    "s": ("time_s", Decimal("1")),
    "sec": ("time_s", Decimal("1")),
    "seconds": ("time_s", Decimal("1")),
    "m": ("time_s", Decimal("60")),
    "min": ("time_s", Decimal("60")),
    "minutes": ("time_s", Decimal("60")),
    "분": ("time_s", Decimal("60")),
    "h": ("time_s", Decimal("3600")),
    "hr": ("time_s", Decimal("3600")),
    "hours": ("time_s", Decimal("3600")),
    "시간": ("time_s", Decimal("3600")),
    "meter": ("dist_m", Decimal("1")),
    "meters": ("dist_m", Decimal("1")),
    "km": ("dist_m", Decimal("1000")),
    "g": ("mass_g", Decimal("1")),
    "kg": ("mass_g", Decimal("1000")),
    "pct": ("ratio", Decimal("1")),
    "%": ("ratio", Decimal("1")),
    "ratio": ("ratio", Decimal("100")),
}

_CURRENCY_SYMBOLS = frozenset("₩$€¥£원엔")
_CURRENCY_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"(₩|원|\bKRW\b)", re.IGNORECASE), "KRW"),
    (re.compile(r"(\$|\bUSD\b)", re.IGNORECASE), "USD"),
    (re.compile(r"(€|\bEUR\b)", re.IGNORECASE), "EUR"),
    (re.compile(r"(¥|엔|\bJPY\b)", re.IGNORECASE), "JPY"),
    (re.compile(r"(£|\bGBP\b)", re.IGNORECASE), "GBP"),
]
_CURRENCY_STRIP_RE = re.compile(r"[₩$€¥£,\s원엔]")
_CURRENCY_CODE_RE = re.compile(r"\b(?:KRW|USD|EUR|JPY|GBP)\b", re.IGNORECASE)
_PLAIN_NUM_START = frozenset("0123456789+-.")

_COLLECTION_FAILURE_SENTINELS = frozenset({
    "COLLECTION_FAILED",
    "__COLLECTION_FAILED__",
    "__UNCOLLECTED__",
    "SYNC_ERROR",
    "FETCH_ERROR",
})
_SENTINEL_FIRST_CHARS = frozenset("Cc_SsFf")

_TZ_NAMED: dict[str, timezone] = {
    "KST": KST,
    "JST": KST,
    "ASIA/SEOUL": KST,
    "UTC": timezone.utc,
    "GMT": timezone.utc,
    "Z": timezone.utc,
    "EST": timezone(timedelta(hours=-5)),
    "EDT": timezone(timedelta(hours=-4)),
    "PST": timezone(timedelta(hours=-8)),
    "PDT": timezone(timedelta(hours=-7)),
}
_OFFSET_RE = re.compile(r"^([+-])(\d{2}):?(\d{2})$")


def _parse_tz(tz_str: str | None) -> timezone:
    if not tz_str:
        return KST
    s = tz_str.strip()
    if s.upper() in _TZ_NAMED:
        return _TZ_NAMED[s.upper()]
    m = _OFFSET_RE.match(s)
    if m:
        sign = 1 if m.group(1) == "+" else -1
        h, mins = int(m.group(2)), int(m.group(3))
        if h <= 23 and mins <= 59:
            return timezone(sign * timedelta(hours=h, minutes=mins))
    return KST


def convert_unit(value: float, from_unit: str, to_unit: str) -> float:
    dec_val = value if isinstance(value, Decimal) else Decimal(str(value))
    return float(convert_unit_decimal(dec_val, from_unit, to_unit))


def convert_unit_decimal(value: Decimal, from_unit: str, to_unit: str) -> Decimal:
    f_key = from_unit.strip().lower()
    t_key = to_unit.strip().lower()
    if f_key == t_key:
        return value
    if f_key not in _UNIT_FAMILIES or t_key not in _UNIT_FAMILIES:
        raise ValueError(f"지원하지 않는 단위 변환: {from_unit!r} -> {to_unit!r}")
    f_fam, f_mul = _UNIT_FAMILIES[f_key]
    t_fam, t_mul = _UNIT_FAMILIES[t_key]
    if f_fam != t_fam:
        raise ValueError(f"서로 다른 단위 계열 변환 불가: {from_unit!r} ({f_fam}) -> {to_unit!r} ({t_fam})")
    return (value * f_mul) / t_mul


def extract_currency(val: Any) -> str | None:
    if not isinstance(val, str) or not val:
        return None
    if val[0] in _PLAIN_NUM_START and val.isascii() and not any(ch.isalpha() for ch in val):
        return None
    s = val.strip()
    if not s:
        return None
    has_sym = any(ch in _CURRENCY_SYMBOLS for ch in s)
    if not has_sym:
        su = s.upper()
        if not ("KRW" in su or "USD" in su or "EUR" in su or "JPY" in su or "GBP" in su):
            return None
    for pat, code in _CURRENCY_PATTERNS:
        if pat.search(s):
            return code
    return None


def parse_decimal(val: Any) -> Decimal | None:
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, int):
        return Decimal(val)
    if isinstance(val, Decimal):
        return val if val.is_finite() else None
    if isinstance(val, float):
        if not math.isfinite(val):
            return None
        return Decimal(str(val))
    s = str(val).strip()
    if not s:
        return None
    if s[0] in _PLAIN_NUM_START and "," not in s and " " not in s:
        try:
            d = Decimal(s)
            return d if d.is_finite() else None
        except InvalidOperation:
            pass
    cleaned = _CURRENCY_STRIP_RE.sub("", s)
    if cleaned and any(ch.isalpha() for ch in cleaned):
        cleaned = _CURRENCY_CODE_RE.sub("", cleaned).strip()
    if not cleaned:
        return None
    try:
        d = Decimal(cleaned)
        return d if d.is_finite() else None
    except InvalidOperation:
        return None


def parse_numeric(val: Any) -> float | None:
    d = parse_decimal(val)
    return float(d) if d is not None else None


def classify_value_state(
    val: Any,
    *,
    uncollected_tokens: tuple[str, ...] = ("UNCOLLECTED", "__UNCOLLECTED__", "미수집", "N/A_UNCOLLECTED"),
) -> ValueState:
    """Strictly distinguish ACTUAL_ZERO, EMPTY_STRING, NULL, UNCOLLECTED, and VALUE."""
    if val is None:
        return ValueState.NULL
    if isinstance(val, str):
        stripped = val.strip()
        if stripped == "":
            return ValueState.EMPTY_STRING
        if stripped.upper() in {t.upper() for t in uncollected_tokens}:
            return ValueState.UNCOLLECTED
        num = parse_numeric(stripped)
        if num is not None and num == 0.0:
            return ValueState.ACTUAL_ZERO
        return ValueState.VALUE
    if isinstance(val, (int, float)) and not isinstance(val, bool):
        if float(val) == 0.0:
            return ValueState.ACTUAL_ZERO
        return ValueState.VALUE
    return ValueState.VALUE


def parse_datetime_kst(val: Any, default_offset: str = "+09:00") -> tuple[datetime | None, bool]:
    """Parse date/datetime/string to timezone-aware KST datetime. Returns (dt_kst, is_date_only)."""
    if val is None or val == "":
        return None, False
    if isinstance(val, datetime):
        default_tz = _parse_tz(default_offset)
        dt = val if val.tzinfo else val.replace(tzinfo=default_tz)
        return dt.astimezone(KST), False
    if isinstance(val, date):
        default_tz = _parse_tz(default_offset)
        return datetime(val.year, val.month, val.day, tzinfo=default_tz).astimezone(KST), True

    s = str(val).strip()
    if len(s) < 8 or not (s[0:4].isdigit() and s[4] in "-/"):
        return None, False

    s = s.replace("/", "-")
    if len(s) == 10 and s[7] == "-" and s[5:7].isdigit() and s[8:10].isdigit():
        try:
            d = date.fromisoformat(s)
            return datetime(d.year, d.month, d.day, tzinfo=KST), True
        except ValueError:
            return None, False

    default_tz = _parse_tz(default_offset)
    iso_s = s[:-1] + "+00:00" if s.endswith("Z") else s
    try:
        dt = datetime.fromisoformat(iso_s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=default_tz)
        return dt.astimezone(KST), False
    except ValueError:
        pass

    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            dt = datetime.strptime(s, fmt).replace(tzinfo=default_tz)
            return dt.astimezone(KST), False
        except ValueError:
            continue
    return None, False


def normalize_string(val: Any, *, case_sensitive: bool = False, strip_ws: bool = True) -> str:
    if val is None:
        return ""
    s = str(val)
    if strip_ws:
        s = re.sub(r"\s+", " ", s.strip())
    if not case_sensitive:
        s = s.lower()
    return s


def normalized_fuzzy_string(value: Any) -> str:
    """[perf] fuzzy_similarity가 매 쌍마다 반복하던 정규화를 키별 1회 계산용으로 분리."""
    return re.sub(r"[\s_\-\(\)\[\].,·]+", "", normalize_string(value))


def fuzzy_similarity(a: Any, b: Any) -> float:
    sa = normalized_fuzzy_string(a)
    sb = normalized_fuzzy_string(b)
    if not sa and not sb:
        return 1.0
    if not sa or not sb:
        return 0.0
    if sa == sb:
        return 1.0
    return round(SequenceMatcher(None, sa, sb).ratio(), 4)


def numeric_tokens(value: Any) -> tuple[str, ...]:
    """[perf] has_numeric_token_conflict가 쌍마다 반복하던 숫자 토큰 추출을 키별 1회 계산용으로 분리."""
    return tuple(re.findall(r"\d+", normalize_string(value)))


def has_numeric_token_conflict(a: Any, b: Any) -> bool:
    """Return True if both strings contain numeric tokens (e.g. branch/ID numbers) that disagree."""
    sa = normalize_string(a)
    sb = normalize_string(b)
    nums_a = re.findall(r"\d+", sa)
    nums_b = re.findall(r"\d+", sb)
    if nums_a and nums_b and nums_a != nums_b:
        return True
    return False


def build_composite_key(
    row: dict[str, Any],
    key_fields: list[str],
    *,
    field_types: dict[str, str] | None = None,
    default_tz: str = "+09:00",
) -> tuple[tuple[Any, ...], dict[str, Any]]:
    parts: list[Any] = []
    key_dict: dict[str, Any] = {}
    ftypes = field_types or {}
    for kf in key_fields:
        raw = row.get(kf)
        ftype = ftypes.get(kf, "")
        if ftype == "date" or kf.endswith("_date") or kf == "date":
            dt, is_d = parse_datetime_kst(raw, default_tz)
            norm = dt.date().isoformat() if (dt and is_d) else (dt.isoformat(timespec="seconds") if dt else normalize_string(raw))
        elif ftype == "numeric":
            num = parse_decimal(raw)
            norm = num.normalize() if num is not None else normalize_string(raw)
        else:
            norm = normalize_string(raw)
        parts.append(norm)
        key_dict[kf] = raw
    return tuple(parts), key_dict


def _is_empty_str(v: Any) -> bool:
    return isinstance(v, str) and (v == "" or v.strip() == "")


def _is_collection_failure(v: Any) -> bool:
    if not isinstance(v, str) or len(v) < 10:
        return False
    s = v.strip()
    if not s or s[0] not in _SENTINEL_FIRST_CHARS:
        return False
    return s.upper() in _COLLECTION_FAILURE_SENTINELS


def compare_values(
    field_name: str,
    left_val: Any,
    right_val: Any,
    *,
    tol: FieldTolerance,
    unit_rule: UnitRule | None = None,
    field_type: str | None = None,
    default_tz: str = "+09:00",
    uncollected_tokens: tuple[str, ...] = ("UNCOLLECTED", "__UNCOLLECTED__", "미수집", "N/A_UNCOLLECTED"),
    distinguish_null_and_empty: bool = True,
) -> tuple[DiscrepancyType | None, Any, Any, str, str, float | None, str]:
    """Compare two values distinguishing ACTUAL_ZERO, EMPTY_STRING, NULL, UNCOLLECTED, and VALUE."""
    l_state = classify_value_state(left_val, uncollected_tokens=uncollected_tokens)
    r_state = classify_value_state(right_val, uncollected_tokens=uncollected_tokens)

    # Collection-failure sentinel guard (Neon): even both-same is not a match.
    l_fail = _is_collection_failure(left_val)
    r_fail = _is_collection_failure(right_val)
    if l_fail or r_fail:
        if l_fail and r_fail and str(left_val).strip().upper() == str(right_val).strip().upper():
            rationale = f"양쪽 모두 수집 실패 상태({left_val!r}) — 정상 일치로 간주할 수 없습니다."
        else:
            rationale = f"수집 실패 상태 불일치: left={left_val!r}, right={right_val!r}"
        return (
            DiscrepancyType.COLLECTION_FAILURE_MISMATCH,
            left_val,
            right_val,
            l_state.value,
            r_state.value,
            None,
            rationale,
        )

    special_states = {ValueState.EMPTY_STRING, ValueState.NULL, ValueState.UNCOLLECTED}
    if l_state in special_states or r_state in special_states:
        if l_state == r_state:
            return None, left_val, right_val, l_state.value, r_state.value, None, f"양쪽 동일 상태({l_state.value})"
        # Neon granular types for the distinguishing cases; STATE_MISMATCH kept otherwise.
        dtype = DiscrepancyType.STATE_MISMATCH
        pair = {l_state, r_state}
        if pair == {ValueState.NULL, ValueState.EMPTY_STRING}:
            if not distinguish_null_and_empty:
                return None, left_val, right_val, l_state.value, r_state.value, None, "양쪽 모두 빈 값(일치)"
            dtype = DiscrepancyType.NULL_VS_EMPTY_MISMATCH
        elif ValueState.ACTUAL_ZERO in pair and pair <= {
            ValueState.ACTUAL_ZERO, ValueState.NULL, ValueState.EMPTY_STRING, ValueState.UNCOLLECTED
        }:
            dtype = DiscrepancyType.ZERO_VS_MISSING_MISMATCH
        return (
            dtype,
            left_val,
            right_val,
            l_state.value,
            r_state.value,
            None,
            f"값 상태 불일치: left={l_state.value}({left_val!r}) vs right={r_state.value}({right_val!r})",
        )

    # Explicit currency mismatch check (before numeric normalization strips symbols)
    if unit_rule is None:
        cur_l = extract_currency(left_val)
        cur_r = extract_currency(right_val)
        if cur_l and cur_r and cur_l != cur_r:
            return (
                DiscrepancyType.CURRENCY_MISMATCH,
                f"{cur_l}:{parse_decimal(left_val)}",
                f"{cur_r}:{parse_decimal(right_val)}",
                l_state.value,
                r_state.value,
                None,
                f"통화 불일치: left={left_val!r} ({cur_l}) vs right={right_val!r} ({cur_r})",
            )

    inferred = field_type
    if not inferred:
        if unit_rule is not None:
            inferred = "numeric"
        elif parse_numeric(left_val) is not None and parse_numeric(right_val) is not None:
            inferred = "numeric"
        else:
            dt_l, _ = parse_datetime_kst(left_val, default_tz)
            dt_r, _ = parse_datetime_kst(right_val, default_tz)
            if dt_l is not None and dt_r is not None:
                inferred = "date"
            else:
                inferred = "string"

    if inferred == "numeric":
        # Exact Decimal decision (0.30 == 0.3; 18-digit integers stay distinct)
        dl = parse_decimal(left_val)
        dr = parse_decimal(right_val)
        if dl is None or dr is None:
            return (
                DiscrepancyType.NUMERIC_MISMATCH,
                float(dl) if dl is not None else left_val,
                float(dr) if dr is not None else right_val,
                l_state.value,
                r_state.value,
                None,
                f"수치 파싱 불가: left={left_val!r}, right={right_val!r}",
            )
        unit_note = ""
        if unit_rule is not None:
            dl = convert_unit_decimal(dl, unit_rule.left_unit, unit_rule.target_unit)
            dr = convert_unit_decimal(dr, unit_rule.right_unit, unit_rule.target_unit)
            unit_note = f" (단위 환산 → {unit_rule.target_unit})"
        diff_dec = dr - dl
        abs_diff = abs(diff_dec)
        within_abs = abs_diff <= Decimal(str(tol.abs_tol))
        within_rel = False
        if not within_abs and tol.rel_tol_pct > 0:
            if dl != Decimal("0"):
                within_rel = (abs_diff / abs(dl)) * Decimal("100") <= Decimal(str(tol.rel_tol_pct))
            else:
                within_rel = abs_diff == Decimal("0")

        def _num_out(d: Decimal) -> Any:
            return str(d.normalize()) if abs(d) >= Decimal("1e15") else float(round(d, 6))

        nl_out, nr_out = _num_out(dl), _num_out(dr)
        diff_f = float(round(diff_dec, 6))
        if within_abs or within_rel:
            return None, nl_out, nr_out, l_state.value, r_state.value, diff_f, f"허용 오차 내 일치{unit_note}"
        return (
            DiscrepancyType.NUMERIC_MISMATCH,
            nl_out,
            nr_out,
            l_state.value,
            r_state.value,
            diff_f,
            f"수치 불일치: left={dl.normalize()}, right={dr.normalize()}, 차이={diff_dec:+f} (abs_tol={tol.abs_tol}, rel_tol={tol.rel_tol_pct}%){unit_note}",
        )

    if inferred == "date":
        dt_l, d_only_l = parse_datetime_kst(left_val, default_tz)
        dt_r, d_only_r = parse_datetime_kst(right_val, default_tz)
        if dt_l is None or dt_r is None:
            return (
                DiscrepancyType.DATE_MISMATCH,
                dt_l.isoformat() if dt_l else left_val,
                dt_r.isoformat() if dt_r else right_val,
                l_state.value,
                r_state.value,
                None,
                f"날짜 파싱 불가: left={left_val!r}, right={right_val!r}",
            )
        if d_only_l and d_only_r:
            sec_diff = abs((dt_r.date() - dt_l.date()).total_seconds())
            nl_str, nr_str = dt_l.date().isoformat(), dt_r.date().isoformat()
        else:
            sec_diff = abs((dt_r - dt_l).total_seconds())
            nl_str, nr_str = dt_l.isoformat(timespec="seconds"), dt_r.isoformat(timespec="seconds")
        if sec_diff <= tol.date_tol_seconds:
            return None, nl_str, nr_str, l_state.value, r_state.value, round(sec_diff, 2), "KST 정규화 날짜 일치"
        return (
            DiscrepancyType.DATE_MISMATCH,
            nl_str,
            nr_str,
            l_state.value,
            r_state.value,
            round(sec_diff, 2),
            f"날짜/시각 불일치: KST {nl_str} vs {nr_str} ({sec_diff:.0f}초 차이)",
        )

    sl = normalize_string(left_val, case_sensitive=tol.case_sensitive, strip_ws=tol.strip_whitespace)
    sr = normalize_string(right_val, case_sensitive=tol.case_sensitive, strip_ws=tol.strip_whitespace)
    if sl == sr:
        return None, sl, sr, l_state.value, r_state.value, None, "문자열 일치"
    sim = fuzzy_similarity(left_val, right_val)
    return (
        DiscrepancyType.STRING_MISMATCH,
        sl,
        sr,
        l_state.value,
        r_state.value,
        round(1.0 - sim, 4),
        f"문자열 불일치: {left_val!r} vs {right_val!r} (유사도 {sim:.2%})",
    )
