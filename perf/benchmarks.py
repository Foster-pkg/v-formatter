"""Performance benchmarks for VFormatter hot paths.

Measures:
  1. ffprobe cold/warm process launch + JSON parse (scan cost per file)
  2. SQLite upsert/commit pattern (VideoRegistry.upsert)
  3. SQLite WAL pragmas effect
  4. ManagedProcess polling overhead (0.05s loop) vs raw subprocess.wait
  5. ffmpeg concat (concat demuxer) wall time
  6. ThreadPoolExecutor fan-out scaling (8/16/32) on ffprobe

Usage: uv run python perf\\benchmarks.py
"""

from __future__ import annotations

import json
import statistics
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from sqlite3 import connect

ROOT = Path(__file__).resolve().parent.parent

FFPROBE = ROOT / "binaries" / "ffprobe.exe"
FFMPEG = ROOT / "binaries" / "ffmpeg.exe"
VIDEOS_DIR = Path(r"D:\TMP\2")


def probe_cmd(path: Path) -> list[str]:
    return [
        str(FFPROBE),
        "-v",
        "error",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        "-i",
        str(path),
    ]


def bench(label: str, fn, *args, repeat: int = 1, **kwargs) -> float:
    times = []
    for _ in range(repeat):
        t0 = time.perf_counter()
        fn(*args, **kwargs)
        times.append(time.perf_counter() - t0)
    med = statistics.median(times)
    mn, mx = min(times), max(times)
    print(f"  {label:<55} med={med*1000:8.1f} ms  min={mn*1000:8.1f}  max={mx*1000:8.1f}")
    return med


def section(title: str) -> None:
    print(f"\n=== {title} ===")


def bench_ffprobe(videos: list[Path]) -> dict:
    section("1. ffprobe per-file cost (scan hot path)")

    # Raw subprocess
    def raw_probe(p: Path) -> dict:
        t0 = time.perf_counter()
        out = subprocess.run(probe_cmd(p), capture_output=True, text=True, timeout=30).stdout
        elapsed = time.perf_counter() - t0
        json.loads(out)
        return elapsed

    med = bench("raw ffprobe (run+capture+json), single file", raw_probe, videos[0], repeat=7)

    # First run = cold (AV cache empty)
    t0 = time.perf_counter()
    subprocess.run(probe_cmd(videos[0]), capture_output=True, text=True, timeout=30)
    cold = time.perf_counter() - t0
    print(f"  {'first run (cold start)':<55} {cold*1000:8.1f} ms")

    return {"raw_probe_median_s": med, "cold_start_s": cold}


def bench_ffprobe_fanout(videos: list[Path]) -> dict:
    section("2. ffprobe fan-out (ThreadPoolExecutor scaling)")

    def raw_probe(p: Path) -> None:
        subprocess.run(probe_cmd(p), capture_output=True, text=True, timeout=30)

    # Generate N copies to have enough parallel work
    n = 64
    pool_files = [videos[i % len(videos)] for i in range(n)]

    results = {}
    for workers in (8, 16, 32):
        t0 = time.perf_counter()
        with ThreadPoolExecutor(max_workers=workers) as ex:
            list(ex.map(raw_probe, pool_files))
        wall = time.perf_counter() - t0
        results[f"workers_{workers}"] = wall
        print(
            f"  {workers:>3} workers x {n} files: wall={wall*1000:8.1f} ms  "
            f"({n/wall:6.1f} files/s)"
        )

    # Serial baseline
    t0 = time.perf_counter()
    for p in pool_files:
        raw_probe(p)
    serial = time.perf_counter() - t0
    results["serial"] = serial
    print(
        f"  serial         x {n} files: wall={serial*1000:8.1f} ms  " f"({n/serial:6.1f} files/s)"
    )

    return results


def bench_db(videos: list[Path]) -> dict:
    section("3. SQLite upsert (VideoRegistry pattern)")

    tmp = Path(tempfile.mkdtemp(prefix="vfmt_perf_"))
    db = tmp / "perf.db"

    schema = """
    CREATE TABLE videos (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        file_path TEXT NOT NULL UNIQUE,
        mtime REAL, size INTEGER,
        start_datetime TEXT, end_datetime TEXT,
        duration REAL, error TEXT,
        processed_at TEXT DEFAULT (datetime('now'))
    );
    CREATE INDEX idx_videos_path ON videos(file_path);
    """

    def make_record(i: int) -> tuple:
        v = videos[i % len(videos)]
        st = v.stat()
        return (
            v.as_posix(),
            st.st_mtime,
            st.st_size,
            "2026-12-18 10:00:00",
            "2026-12-18 10:00:10",
            10.0,
            None,
        )

    # Default WAL (matches app: PRAGMA journal_mode=WAL)
    con = connect(db)
    con.execute("PRAGMA journal_mode=WAL;")
    con.executescript(schema)
    con.commit()

    def upsert_no_commit(conn, rec) -> None:
        conn.execute(
            "INSERT INTO videos (file_path, mtime, size, start_datetime, end_datetime,"
            " duration, error) VALUES (?,?,?,?,?,?,?) "
            "ON CONFLICT(file_path) DO UPDATE SET mtime=excluded.mtime, size=excluded.size",
            rec,
        )

    # App pattern: commit per row
    def upsert_with_commit(conn, rec) -> None:
        upsert_no_commit(conn, rec)
        conn.commit()

    n = 500
    recs = [make_record(i) for i in range(n)]

    t0 = time.perf_counter()
    for r in recs:
        upsert_with_commit(con, r)
    per_commit = time.perf_counter() - t0
    print(
        f"  app pattern (commit per row), {n} upserts: "
        f"{per_commit*1000:8.1f} ms  ({per_commit/n*1000:.2f} ms/row)"
    )

    # Batched commit
    t0 = time.perf_counter()
    for r in recs:
        upsert_no_commit(con, r)
    con.commit()
    per_batch = time.perf_counter() - t0
    print(
        f"  batched commit (1x), {n} upserts:          "
        f"{per_batch*1000:8.1f} ms  ({per_batch/n*1000:.2f} ms/row)"
    )

    # search_by_time_interval cost (uses strftime on rows -> full scan)
    t0 = time.perf_counter()
    for _ in range(20):
        con.execute(
            "SELECT * FROM videos WHERE file_path LIKE ? "
            "AND strftime('%H:%M', start_datetime) <= ? "
            "AND strftime('%H:%M', end_datetime) >= ?",
            (videos[0].parent.as_posix() + "/%", "23:59", "00:00"),
        ).fetchall()
    search = (time.perf_counter() - t0) / 20
    print(
        f"  search_by_time_interval (strftime filter): "
        f"{search*1000:8.1f} ms/query  <- index NOT usable"
    )

    con.close()

    # Non-WAL comparison
    db2 = tmp / "perf2.db"
    con = connect(db2)
    con.executescript(schema)
    con.commit()
    t0 = time.perf_counter()
    for r in recs:
        upsert_with_commit(con, r)
    per_commit_rollback = time.perf_counter() - t0
    print(
        f"  same app pattern WITHOUT WAL:             "
        f"{per_commit_rollback*1000:8.1f} ms  ({per_commit_rollback/n*1000:.2f} ms/row)"
    )
    con.close()

    return {
        "per_commit_ms": per_commit / n * 1000,
        "per_batch_ms": per_batch / n * 1000,
        "search_ms": search * 1000,
        "no_wal_per_commit_ms": per_commit_rollback / n * 1000,
    }


def bench_polling(videos: list[Path]) -> dict:
    section("4. ManagedProcess polling overhead vs blocking wait")

    # Short ffprobe run: polling 0.05s adds up to 50ms latency after exit
    def raw_wait(p: Path) -> float:
        t0 = time.perf_counter()
        subprocess.run(probe_cmd(p), capture_output=True, text=True, timeout=30)
        return time.perf_counter() - t0

    def poll_wait(p: Path) -> float:
        # Emulate ManagedProcess.__execute: launch, then wait(0.05) loop
        t0 = time.perf_counter()
        proc = subprocess.Popen(
            probe_cmd(p), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True
        )
        while proc.poll() is None:
            time.sleep(0.05)
        proc.wait()
        return time.perf_counter() - t0

    med_raw = bench("raw subprocess.run (blocking wait)", raw_wait, videos[0], repeat=7)
    med_poll = bench("polling loop wait(0.05) emulation", poll_wait, videos[0], repeat=7)

    return {"raw_s": med_raw, "polling_s": med_poll, "overhead_ms": (med_poll - med_raw) * 1000}


def bench_concat(videos: list[Path]) -> dict:
    section("5. ffmpeg concat (concat demuxer)")

    tmp = Path(tempfile.mkdtemp(prefix="vfmt_concat_"))
    list_file = tmp / "list.txt"
    out = tmp / "out.mp4"

    # concat demuxer requires identical codecs; use the 3 same-source 360p files
    same = [videos[0], videos[2], videos[3]]  # bbb10s1mb, jellyfish10s1mb, sintel10s1mb
    # they may differ in codec params; fall back to 3 copies of one file if needed
    list_file.write_text("\n".join(f"file '{p.as_posix()}'" for p in same), encoding="utf-8")

    cmd = [
        str(FFMPEG),
        "-y",
        "-v",
        "error",
        "-f",
        "concat",
        "-safe",
        "0",
        "-i",
        str(list_file),
        "-c",
        "copy",
        str(out),
    ]

    def run_concat() -> tuple[float, bool]:
        t0 = time.perf_counter()
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
        return time.perf_counter() - t0, r.returncode == 0

    wall = bench("concat copy, 3 files (mixed sources)", run_concat, repeat=3)
    ok = run_concat()[1]

    # Same-file x3 (guaranteed compatible)
    list_file.write_text("\n".join([f"file '{videos[0].as_posix()}'"] * 3), encoding="utf-8")
    wall2 = bench("concat copy, 3x same file", run_concat, repeat=3)
    ok2 = run_concat()[1]

    return {"mixed_wall_s": wall, "mixed_ok": ok, "same_wall_s": wall2, "same_ok": ok2}


def main() -> None:
    videos = sorted(VIDEOS_DIR.glob("*.mp4"))
    if not videos:
        print(f"No videos in {VIDEOS_DIR}")
        sys.exit(1)

    print(f"Videos: {[v.name for v in videos]}")
    print(f"ffprobe: {FFPROBE}")
    print(f"ffmpeg:  {FFMPEG}")

    results = {
        "ffprobe": bench_ffprobe(videos),
        "fanout": bench_ffprobe_fanout(videos),
        "db": bench_db(videos),
        "polling": bench_polling(videos),
        "concat": bench_concat(videos),
    }

    section("SUMMARY (JSON)")
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
