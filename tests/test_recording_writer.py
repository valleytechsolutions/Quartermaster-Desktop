"""Journal hot-path allocation stays bounded without changing durable row ownership."""

import csv
import io
import tracemalloc

import pytest

from quartermaster import wigle
def rows_of(path):
    with path.open(encoding="utf-8", newline="") as stream:
        next(stream)
        return list(csv.DictReader(stream))


def test_repeated_journal_rows_do_not_allocate_a_large_serialization_workspace(tmp_path):
    writer = wigle.WigleWriter(tmp_path / "recording.csv", sync_every=3600)
    row = ["02:00:00:00:00:01", 'quoted, "network"', "[WPA2][ESS]", "2026-12-26 10:00:00",
           36, 5180, -60, "25.1000000", "-77.1000000", 5, 3, "", "", "WIFI"]
    writer.write_row(row)
    writer.sync(force=True)
    # Measure work after the writer is ready, not its one-time initialization.
    # Small rows must not repeatedly allocate an entire 32K-character CSV workspace.
    tracemalloc.start()
    try:
        before = tracemalloc.get_traced_memory()[0]
        for _ in range(250):
            writer.write_row(row)
        _, peak = tracemalloc.get_traced_memory()
        assert peak - before < 64 * 1024
    finally:
        tracemalloc.stop()
        writer.close()
    assert len(rows_of(writer.path)) == 251


def test_reused_journal_serialization_keeps_exact_bytes_and_offsets(tmp_path):
    path = tmp_path / "recording.csv"
    writer = wigle.WigleWriter(path, sync_every=3600)
    rows = [
        ["02:00:00:00:00:01", 'wide, "name" ' + "測試" * 100, "[WPA2][ESS]", 1, 36, 5180, -50,
         "25.1234567", "-77.7654321", 5.5, 3.1, "", "", "WIFI"],
        ["02:00:00:00:00:02", "", "[ESS]", 2, 1, 2412, -80, 25, -77, "", 7, "", "", "WIFI"],
        ["02:00:00:00:00:03", "é🙂\n\"another\"", "Misc [LE]", 3, 0, "", -70, 25, -77,
         0, 5, "", 76, "BLE"],
    ]
    expected = io.StringIO(newline="")
    csv.writer(expected, lineterminator="\n", quoting=csv.QUOTE_MINIMAL).writerows(rows)
    first = writer.size
    offsets = []
    for row in rows:
        offsets.append(writer.size)
        writer.write_row(row)
    writer.sync(force=True)
    assert path.read_bytes()[first:] == expected.getvalue().encode("utf-8")
    assert writer.size == path.stat().st_size
    assert writer._safe == (writer.size, len(rows))
    writer.close()
    with path.open("rb") as source:
        for offset, row in zip(offsets, rows):
            source.seek(offset)
            assert source.read(17).decode() == row[0]


def test_oversized_and_malformed_rows_leave_no_data_or_workspace_for_next_row(tmp_path):
    writer = wigle.WigleWriter(tmp_path / "recording.csv", sync_every=3600)
    header = writer.size
    large = ["02:00:00:00:00:01", 'x,"é"' * 30000, "WIFI"]
    normal = ["02:00:00:00:00:02", "normal", "WIFI"]

    class Invalid:
        def __str__(self):
            raise ValueError("invalid field")

    tracemalloc.start()
    try:
        writer.write_row(large)
        large_size = writer.size
        with pytest.raises(ValueError, match="invalid field"):
            writer.write_row([large[1], Invalid()])
        assert writer.size == large_size and writer.rows == 1
        writer.write_row(normal)
        writer.sync(force=True)
        # The valid large row may be saved, but its multi-megabyte workspace
        # must not stay attached to a writer for the remainder of the drive.
        assert tracemalloc.get_traced_memory()[0] < 256 * 1024
    finally:
        tracemalloc.stop()
        writer.close()
    expected = io.StringIO(newline="")
    csv.writer(expected, lineterminator="\n").writerows([large, normal])
    assert writer.path.read_bytes()[header:] == expected.getvalue().encode("utf-8")
    assert writer._safe == (writer.size, 2)


