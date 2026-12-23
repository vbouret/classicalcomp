from app.schemas import AnalysisResult


def _fmt_time(sec: float) -> str:
    total = int(round(sec))
    mins, rem = divmod(total, 60)
    return f"{mins}:{rem:02d}"


def build_listening_guide(result: AnalysisResult) -> str:
    """Generate a plain-English comparative listening guide from computed analytics."""
    s = result.summary
    la = result.label_a
    lb = result.label_b

    parts: list[str] = []

    # 1. Tempo & Rubato
    diff = s.overall_tempo_ratio_pct - 100.0
    if abs(diff) < 1.5:
        tempo_sentence = (
            f"Overall pacing is very close ({s.overall_tempo_ratio_pct:.1f}% tempo ratio, "
            f"{_fmt_time(s.duration_a_sec)} vs {_fmt_time(s.duration_b_sec)})."
        )
    elif diff > 0:
        tempo_sentence = (
            f"{lb} runs faster overall ({s.overall_tempo_ratio_pct:.1f}% tempo ratio, "
            f"{_fmt_time(s.duration_b_sec)} vs {_fmt_time(s.duration_a_sec)} for {la})."
        )
    else:
        tempo_sentence = (
            f"{lb} takes a broader, slower overall pace ({s.overall_tempo_ratio_pct:.1f}% tempo ratio, "
            f"{_fmt_time(s.duration_b_sec)} vs {_fmt_time(s.duration_a_sec)} for {la})."
        )

    rubato_note = (
        f"Local tempo divergence averages {s.mean_abs_tempo_diff_pct:.1f}% "
        f"with a rubato volatility of {s.rubato_volatility_pct:.1f}%."
    )
    parts.append(f"{tempo_sentence} {rubato_note}")

    # 2. Dynamics & Color
    dr_diff = s.dynamic_range_b_db - s.dynamic_range_a_db
    if abs(dr_diff) < 1.5:
        dr_note = (
            f"Both recordings offer comparable dynamic range "
            f"({s.dynamic_range_a_db:.1f} dB vs {s.dynamic_range_b_db:.1f} dB)."
        )
    elif dr_diff > 0:
        dr_note = (
            f"{lb} preserves a wider dynamic range ({s.dynamic_range_b_db:.1f} dB vs "
            f"{s.dynamic_range_a_db:.1f} dB for {la})."
        )
    else:
        dr_note = (
            f"{la} has a wider dynamic range ({s.dynamic_range_a_db:.1f} dB vs "
            f"{s.dynamic_range_b_db:.1f} dB for {lb})."
        )

    if abs(s.mean_brightness_delta_hz) < 60:
        color_note = "Their tonal brightness is closely matched."
    elif s.mean_brightness_delta_hz > 0:
        color_note = (
            f"{lb} leans noticeably brighter on average ({s.mean_brightness_delta_hz:+.0f} Hz spectral centroid)."
        )
    else:
        color_note = (
            f"{lb} leans warmer/darker on average ({s.mean_brightness_delta_hz:+.0f} Hz spectral centroid)."
        )
    parts.append(f"{dr_note} {color_note}")

    # 3. Articulation, HPSS & Tuning
    hpss_diff = s.percussive_ratio_b_pct - s.percussive_ratio_a_pct
    if abs(hpss_diff) >= 2.0:
        more_perc = lb if hpss_diff > 0 else la
        less_perc = la if hpss_diff > 0 else lb
        art_note = (
            f"{more_perc} exhibits sharper transient/percussive energy "
            f"({s.percussive_ratio_b_pct:.1f}% vs {s.percussive_ratio_a_pct:.1f}%), "
            f"suggesting crisper articulation or less sustain/pedal than {less_perc}."
        )
    else:
        art_note = (
            f"Attack-to-sustain (HPSS) balance is similar "
            f"({s.percussive_ratio_a_pct:.1f}% vs {s.percussive_ratio_b_pct:.1f}% percussive)."
        )

    if s.tuning_offset_a_cents is not None and s.tuning_offset_b_cents is not None:
        tuning_note = (
            f"Concert pitch sits at {s.tuning_offset_a_cents:+.0f}¢ ({la}) vs "
            f"{s.tuning_offset_b_cents:+.0f}¢ ({lb}) relative to A=440 Hz."
        )
    else:
        tuning_note = ""
    parts.append(f"{art_note} {tuning_note}".strip())

    # 4. Harmony & Key Match
    if result.key_timeline:
        parts.append(
            f"Tonal centers align across {s.key_match_pct:.0f}% of the timeline "
            f"(key changes detected: {s.key_changes_a} in {la}, {s.key_changes_b} in {lb})."
        )

    # 5. Listening Tips (first 2 standout highlights)
    if result.highlights:
        tips = [f"{_fmt_time(h.time_a_sec)} ({h.kind.replace('_', ' ')})" for h in result.highlights[:3]]
        parts.append(f"Suggested moments to A/B first: {', '.join(tips)}.")

    if s.repeat_flags_count > 0:
        parts.append(
            f"Note: {s.repeat_flags_count} alignment plateau/jump segment(s) were flagged—check for skipped or added repeats."
        )

    return " ".join(parts)
