"""Load the bundled native library from an installed edifabric-x12 wheel and check every 2.0.0 entry point on it.

Run from anywhere; the sample model and EDI are read from this repository. Uses the demo serial unless
EDIFABRIC_SERIAL is set: one token and a few parses, to stay well inside its daily quota.
Set EDIFABRIC_X12_LIB to check a library that isn't bundled, such as a new native build.
"""

import io
import json
import os
import sys
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
os.chdir(Path.home())  # keep a library in the repository root from being picked up instead
sys.path = [p for p in sys.path if Path(p or ".").resolve() != ROOT]

import edifabric_x12 as ef  # noqa: E402

library = ef.load_library()
loaded = Path(library._name).resolve()
package = Path(ef.__file__).resolve().parent
if loaded.parent != package and not os.environ.get("EDIFABRIC_X12_LIB"):
    raise SystemExit(f"expected the bundled library in {package}, loaded {loaded}")
print(f"loaded {loaded}")
version = ef.get_app_version()
print(f"get_app_version -> {version}")
if version < 200:
    raise SystemExit(f"expected ediFabric Native 2.0.0 or later, got {version}")

# The license check uses OpenSSL on Linux, which loading alone doesn't.
ef.ensure_token(os.environ.get("EDIFABRIC_SERIAL") or "bd96a836feca45cb91c86ee65d281f52", 3600)
print("ensure_token -> ok")


def expect(condition: bool, what: str) -> None:
    if not condition:
        raise SystemExit(f"FAILED: {what}")
    print(f"ok: {what}")


# Models by value: the sample model, so nothing is downloaded.
ef.add_model((ROOT / "map" / "model837P.json").read_bytes())
expect(ef.count_models() > 0, "add_model, count_models")
edi = (ROOT / "edi" / "837p.txt").read_bytes()

# Typed numbers, then build_with_models back to the same EDI.
typed = json.dumps({"json": {"typed_numbers": True}})
output, offset = ef.parse(edi, ef.ParseMode.JSON_VALIDATE, typed)
transactions = output[:offset]
expect('"TotalClaimChargeAmount_02":100,' in transactions.replace(" ", ""), "parse with typed numbers")
rebuilt = ef.build_with_models(transactions, "\n")
expect(rebuilt.replace("\r", "").strip() == edi.decode().replace("\r", "").strip(), "build_with_models round trip")

# parse_stream gives the same output as parse, in blocks; an error in the sink stops it and is raised.
sink = io.BytesIO()
length, stream_offset = ef.parse_stream(edi, sink, ef.ParseMode.JSON_VALIDATE, typed)
expect(sink.getvalue().decode() == output and length == len(sink.getvalue()) and stream_offset == offset,
       "parse_stream == parse")


def refuse(_block: bytes) -> None:
    raise OSError("disk full")


try:
    ef.parse_stream(edi, refuse)
    raise SystemExit("FAILED: parse_stream ignored the sink's error")
except OSError:
    print("ok: parse_stream raises the sink's error")

# Two split sessions at once, on two threads.
split_config = json.dumps({"split": {"segment_id": "LX", "segment_depth": 6, "loop_id": "2400"}})
counts = {}


def split(index: int) -> None:
    with ef.open_split(edi, ef.ParseMode.JSON, split_config) as session:
        counts[index] = sum(1 for _ in session)


threads = [threading.Thread(target=split, args=(i,)) for i in range(2)]
for thread in threads:
    thread.start()
for thread in threads:
    thread.join()
expect(len(counts) == 2 and counts[0] == counts[1] > 0, f"split sessions on two threads {counts}")

# A merge by the models gives the segments build_with_models gives.
with ef.open_merge_with_models(transactions) as merge:
    segments = list(merge)
expect(b"".join(segments).decode() == ef.build_with_models(transactions), "open_merge_with_models")
try:
    merge.next()
    raise SystemExit("FAILED: a closed session was used")
except ValueError:
    print("ok: a closed session can't be used")

ef.clear_models()
expect(ef.count_models() == 0, "clear_models")
try:
    ef.remove_model("837")
    raise SystemExit("FAILED: remove_model of a key never added")
except ef.EdiFabricError as error:
    expect(error.code == ef.ErrorCode.MODEL_NOT_FOUND, "remove_model of a key never added -> 642")
print("smoke test passed")
