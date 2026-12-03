"""Pure-Python MPEG Layer III frame parser and lossless silence-point audio splitter."""
from __future__ import annotations

import math

_MP3_BITRATES_V1_L3 = (0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320, 0)
_MP3_BITRATES_V2_L3 = (0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160, 0)
_MP3_SAMPLE_RATES = {
    3: (44100, 48000, 32000),  # MPEG1
    2: (22050, 24000, 16000),  # MPEG2
    0: (11025, 12000, 8000),   # MPEG2.5
}


def estimate_mp3_duration_seconds(data: bytes) -> float | None:
    """Walk MPEG Layer III frame headers in pure Python to measure actual MP3 duration."""
    if not data or len(data) < 4:
        return None
    pos = 0
    if data[:3] == b"ID3" and len(data) >= 10:
        tag_size = (
            ((data[6] & 0x7F) << 21)
            | ((data[7] & 0x7F) << 14)
            | ((data[8] & 0x7F) << 7)
            | (data[9] & 0x7F)
        )
        pos = 10 + tag_size

    total_sec = 0.0
    frames = 0
    n = len(data)
    while pos + 4 <= n:
        if data[pos] != 0xFF or (data[pos + 1] & 0xE0) != 0xE0:
            pos += 1
            continue
        b1, b2 = data[pos + 1], data[pos + 2]
        version_id = (b1 >> 3) & 0x03
        layer = (b1 >> 1) & 0x03
        bitrate_idx = (b2 >> 4) & 0x0F
        sr_idx = (b2 >> 2) & 0x03
        padding = (b2 >> 1) & 0x01
        if version_id == 1 or layer != 1 or bitrate_idx in (0, 15) or sr_idx == 3:
            pos += 1
            continue
        sr = _MP3_SAMPLE_RATES[version_id][sr_idx]
        if version_id == 3:
            bitrate = _MP3_BITRATES_V1_L3[bitrate_idx] * 1000
            samples_per_frame = 1152
            frame_len = (144 * bitrate) // sr + padding
        else:
            bitrate = _MP3_BITRATES_V2_L3[bitrate_idx] * 1000
            samples_per_frame = 576
            frame_len = (72 * bitrate) // sr + padding
        if frame_len < 4 or pos + frame_len > n:
            break
        total_sec += samples_per_frame / sr
        frames += 1
        pos += frame_len

    return round(total_sec, 2) if frames > 0 else None


def _parse_mp3_frames(data: bytes) -> list[tuple[int, int, float, float]]:
    """Return list of (start_offset, end_offset, duration_sec, activity_score) for each MPEG Layer III frame."""
    if not data or len(data) < 4:
        return []
    pos = 0
    if data[:3] == b"ID3" and len(data) >= 10:
        tag_size = (
            ((data[6] & 0x7F) << 21)
            | ((data[7] & 0x7F) << 14)
            | ((data[8] & 0x7F) << 7)
            | (data[9] & 0x7F)
        )
        pos = 10 + tag_size

    frames: list[tuple[int, int, float, float]] = []
    n = len(data)
    while pos + 4 <= n:
        if data[pos] != 0xFF or (data[pos + 1] & 0xE0) != 0xE0:
            pos += 1
            continue
        b1, b2 = data[pos + 1], data[pos + 2]
        version_id = (b1 >> 3) & 0x03
        layer = (b1 >> 1) & 0x03
        bitrate_idx = (b2 >> 4) & 0x0F
        sr_idx = (b2 >> 2) & 0x03
        padding = (b2 >> 1) & 0x01
        if version_id == 1 or layer != 1 or bitrate_idx in (0, 15) or sr_idx == 3:
            pos += 1
            continue
        sr = _MP3_SAMPLE_RATES[version_id][sr_idx]
        if version_id == 3:
            bitrate = _MP3_BITRATES_V1_L3[bitrate_idx] * 1000
            samples_per_frame = 1152
            frame_len = (144 * bitrate) // sr + padding
        else:
            bitrate = _MP3_BITRATES_V2_L3[bitrate_idx] * 1000
            samples_per_frame = 576
            frame_len = (72 * bitrate) // sr + padding
        if frame_len < 4 or pos + frame_len > n:
            break
        payload = data[pos + 4 : pos + frame_len]
        if not frames and (b"Xing" in payload[:48] or b"Info" in payload[:48]):
            pos += frame_len
            continue
        body = payload[12:] if len(payload) > 16 else payload
        if body:
            active_bytes = sum(1 for byte in body if byte not in (0, 255))
            activity = (active_bytes / len(body)) + (len(set(body)) / 256.0)
        else:
            activity = 0.0
        frames.append((pos, pos + frame_len, samples_per_frame / sr, activity))
        pos += frame_len
    return frames


def split_mp3_audio_by_silence(
    data: bytes,
    max_chunk_seconds: float = 48.0,
    min_chunk_seconds: float = 12.0,
) -> list[tuple[bytes, float]] | None:
    """Losslessly split an MP3 stream into balanced <= max_chunk_seconds chunks at the quietest pause frames."""
    frames = _parse_mp3_frames(data)
    if len(frames) < 4:
        return None
    total_sec = sum(f[2] for f in frames)
    if total_sec <= max_chunk_seconds:
        return [(data[frames[0][0] : frames[-1][1]], round(total_sec, 2))]

    num_chunks = max(2, math.ceil(total_sec / max_chunk_seconds))
    cum_t: list[float] = []
    acc = 0.0
    for f in frames:
        acc += f[2]
        cum_t.append(acc)
    n_f = len(frames)
    smooth_act = [
        sum(frames[j][3] for j in range(max(0, i - 2), min(n_f, i + 3))) / (min(n_f, i + 3) - max(0, i - 2))
        for i in range(n_f)
    ]

    cut_indices: list[int] = [0]
    prev_idx = 0
    prev_t = 0.0
    for k in range(1, num_chunks):
        rem_chunks = num_chunks - k
        ideal_t = prev_t + (total_sec - prev_t) / (rem_chunks + 1)
        lo_t = max(prev_t + min_chunk_seconds, ideal_t - 12.0)
        hi_t = min(prev_t + max_chunk_seconds, total_sec - rem_chunks * min_chunk_seconds, ideal_t + 8.0)
        if hi_t < lo_t:
            hi_t = min(prev_t + max_chunk_seconds, total_sec - 1.0)
            lo_t = min(lo_t, hi_t)

        best_idx: int | None = None
        best_score = float("inf")
        for idx in range(prev_idx + 1, n_f - 1):
            t = cum_t[idx]
            if t < lo_t:
                continue
            if t > hi_t:
                break
            score = smooth_act[idx] + abs(t - ideal_t) * 0.015
            if score < best_score:
                best_score = score
                best_idx = idx

        if best_idx is None:
            best_idx = prev_idx + 1
            for idx in range(prev_idx + 1, n_f - 1):
                if cum_t[idx] <= prev_t + max_chunk_seconds:
                    best_idx = idx
                else:
                    break
        cut_indices.append(best_idx + 1)
        prev_idx = best_idx + 1
        prev_t = cum_t[best_idx]
    cut_indices.append(n_f)

    chunks: list[tuple[bytes, float]] = []
    for a, b in zip(cut_indices[:-1], cut_indices[1:]):
        if a >= b:
            continue
        seg_bytes = data[frames[a][0] : frames[b - 1][1]]
        seg_dur = round(sum(f[2] for f in frames[a:b]), 2)
        if seg_bytes and seg_dur > 0:
            chunks.append((seg_bytes, seg_dur))
    return chunks if len(chunks) >= 2 else None
