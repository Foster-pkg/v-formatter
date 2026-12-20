"""Scan: 264DV without ffprobe, which records are rescanned, one "done" per directory."""

import sys
import threading
from pathlib import Path
from types import SimpleNamespace

from test_dvr import key_frame, write_dvr

from vformatter.core.database import Registry, VideoRegistry
from vformatter.core.meta import VideoMetaProcessor
from vformatter.processes import ProcessState
from vformatter.ui.models import VideoDirStatus
from vformatter.workers import processing_workers
from vformatter.workers.processing_workers import ItemScan, ScanWorker, scan_status

MISSING_FFPROBE = Path("C:/nowhere/ffprobe.exe")


def test_dvr_file_is_read_from_its_header_without_ffprobe(tmp_path):
    dvr = write_dvr(tmp_path / "a.h264", [key_frame(b"K")])
    p = VideoMetaProcessor(MISSING_FFPROBE, None).probe_process(dvr)

    res = p.run()

    assert res.success  # ffprobe does not exist: it was never started
    assert p.header_model.duration == 101


def test_other_files_still_go_to_ffprobe(tmp_path):
    video = tmp_path / "a.mp4"
    video.write_bytes(b"not a dvr file")
    p = VideoMetaProcessor(MISSING_FFPROBE, None).probe_process(video)

    res = p.run()

    assert p.header_model is None
    assert res.state is ProcessState.FAILED


def test_only_outdated_records_are_rescanned(tmp_path):
    registry = Registry(tmp_path / "t.db", VideoRegistry)
    registry.init()
    try:
        meta = VideoMetaProcessor(MISSING_FFPROBE, registry.videos)
        dvr = write_dvr(tmp_path / "dvr.h264", [key_frame(b"K")])
        raw = tmp_path / "raw.h264"
        raw.write_bytes(b"\x00\x00\x00\x01\x67raw")
        changed = tmp_path / "changed.mp4"
        changed.write_bytes(b"x")
        new = tmp_path / "new.mp4"
        new.write_bytes(b"x")

        header = VideoMetaProcessor.parse_dvr_header(dvr)
        meta.update(header.model_copy(update={"duration": 0}))  # made before headers were read
        for path in (raw, changed):
            meta.update(VideoMetaProcessor.parse_video_info(path, ["{}"]))  # no duration
        changed.write_bytes(b"xx")

        assert meta.files_to_scan([dvr, raw, changed, new]) == [dvr, changed, new]
    finally:
        registry.close()


def test_directory_status():
    assert scan_status({Path("a"): ItemScan.scanned, Path("b"): ItemScan.current}) is (
        VideoDirStatus.done
    )
    assert scan_status({Path("a"): ItemScan.failed}) is VideoDirStatus.error
    assert scan_status({Path("a"): ItemScan.failed, Path("b"): ItemScan.stopped}) is (
        VideoDirStatus.stopped
    )


def test_last_files_finishing_together_post_one_done_event(monkeypatch):
    target = Path("D:/cam")
    files = {n: target / f"{n}.h264" for n in range(1, 201)}
    context = SimpleNamespace(
        concat_structure=SimpleNamespace(data={target: SimpleNamespace(files=files)})
    )
    events = []
    monkeypatch.setattr(
        processing_workers.QCoreApplication, "postEvent", lambda receiver, e: events.append(e)
    )
    monkeypatch.setattr(sys, "getswitchinterval", sys.getswitchinterval)
    sys.setswitchinterval(1e-6)  # switch threads as often as possible
    try:
        worker = ScanWorker(context, None, meta_processor=None)
        record = worker._ScanWorker__record
        barrier = threading.Barrier(len(files))

        def finish(path: Path) -> None:
            barrier.wait()
            record(target, path, ItemScan.scanned)

        threads = [threading.Thread(target=finish, args=(path,)) for path in files.values()]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
    finally:
        sys.setswitchinterval(0.005)

    assert len(events) == 1
    assert events[0].meta["status"] is VideoDirStatus.done
