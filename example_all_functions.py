"""
Walkthrough of every function in the ediFabric Native X12 C ABI.

Each section calls one group of entry points and prints the result, so the
output doubles as a reference for what each call returns.

Usage:
    python example_all_functions.py
    python example_all_functions.py --serial YOUR_SERIAL
    python example_all_functions.py --lib /path/to/edifabric-x12-tools.dll
"""

from __future__ import annotations

import argparse
import ctypes
import io
import json
import os
import sys
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

import edifabric_x12 as ef

# Free plan serial published in the ediFabric Native documentation.
DEFAULT_SERIAL = "bd96a836feca45cb91c86ee65d281f52"

ROOT = Path(__file__).resolve().parent
MAP_PATH = ROOT / "map" / "map.json"
MODEL_837P_PATH = ROOT / "map" / "model837P.json"
SAMPLE_EDI_PATH = ROOT / "edi" / "837p.txt"
SAMPLE_EDI_INVALID_PATH = ROOT / "edi" / "837p_error.txt"

SAMPLE_EDI = SAMPLE_EDI_PATH.read_text(encoding="utf-8")
SAMPLE_EDI_INVALID = SAMPLE_EDI_INVALID_PATH.read_text(encoding="utf-8")

# Validation levels are 0 - no validation; 1 - syntax only; 2 - limits and codes; 3 - balancing; 4 - inter segment. The levels macth the HIPAA SNIP validation levels.
PARSE_CONFIG = {
    "validate": {
        "regex": None,
        "date_format": None,
        "time_format": None,
        "skip_seq_count": False,
        "skip_hl_seq": False,
        "snip_level": 4,
        "max_errors": 100,
    },
    "ack": {
        "supress_ta1": False,
        "ak901p": False,
        "gen_for_valid": True,
        "gen997": False,
    },
}

SPLIT_CONFIG = dict(PARSE_CONFIG, split={"segment_id": "LX", "segment_depth": 6, "loop_id": "2400"})

# .NET DateTime ticks are 100ns intervals since year 1.
TICKS_PER_SECOND = 10_000_000
DOTNET_EPOCH = datetime(1, 1, 1, tzinfo=timezone.utc)


def section(title: str) -> None:
    print()
    print("=" * 70)
    print(title)
    print("=" * 70)


def preview(text: str, limit: int = 400) -> str:
    return text if len(text) <= limit else text[:limit] + " ..."


def ticks_to_utc(ticks: int) -> str:
    if not ticks:
        return "no token set"
    return (DOTNET_EPOCH + timedelta(seconds=ticks / TICKS_PER_SECOND)).isoformat()


def load_local_map() -> dict:
    """Load MAP/Map.json and point each entry at the local MAP folder."""
    model_map = json.loads(MAP_PATH.read_text(encoding="utf-8"))
    map_dir = str(MAP_PATH.parent.resolve())
    for entry in model_map.get("maps", {}).values():
        entry["location"] = map_dir
    return model_map

def load_online_map() -> dict:
    """Load MAP/Map.json and point each entry at the local MAP folder."""
    model_map = json.loads(MAP_PATH.read_text(encoding="utf-8"))
    model_map["default"] = DEFAULT_SERIAL
    
    return model_map


def demo_errors() -> None:
    """get_error, free_error"""
    section("Error messages: get_error, free_error")

    for code in (ef.ErrorCode.INSUFFICIENT_CAPACITY, ef.ErrorCode.MAP_NOT_SET, ef.ErrorCode.LICENSE_NOT_SET):
        print(f"  get_error({int(code):>3}) -> {ef.get_error(code)}")

    # The raw export hands back a heap pointer that the caller owns.
    lib = ef.load_library()
    pointer = lib.get_error(int(ef.ErrorCode.TOKEN_EXPIRED))
    message = ctypes.cast(pointer, ctypes.c_char_p).value.decode("utf-8")
    ef.free_error(pointer)
    print(f"  raw get_error(631) -> {message}")
    print("  free_error(pointer) released the string")


def demo_logging(log_path: Path) -> None:
    """init_logger, get_app_version"""
    section("Lifecycle: init_logger, get_app_version")

    ef.init_logger(str(log_path), ef.LogLevel.TRACE)
    print(f"  init_logger -> logging to {log_path}")
    print(f"  get_app_version -> {ef.get_app_version()}")


def demo_set_online_map() -> None:
    """set_map"""
    section("Model map: set_map online, default is the serial key")

    model_map = load_online_map()
    ef.set_map(json.dumps(model_map))
    keys = ", ".join(model_map.get("maps", {})) or "(none)"
    print(f"  set_map <- {MAP_PATH.relative_to(ROOT)}")
    print(f"  default={model_map.get('default')!r}, local maps={keys}")
    
def demo_set_local_map() -> None:
    """set_map"""
    section("Model map: set_map local, default is blank")

    model_map = load_local_map()
    ef.set_map(json.dumps(model_map))
    keys = ", ".join(model_map.get("maps", {})) or "(none)"
    print(f"  set_map <- {MAP_PATH.relative_to(ROOT)}")
    print(f"  default={model_map.get('default')!r}, local maps={keys}")


def demo_parse() -> str:
    """parse in mode 1"""
    section("Parse: parse (mode 1, JSON only)")

    output, offset = ef.parse(SAMPLE_EDI, ef.ParseMode.JSON)
    print(f"  {len(output)} bytes of JSON, offset={offset}")
    print(f"  {preview(output)}")
    return output


def demo_parse_validate() -> None:
    """parse in mode 2"""
    section("Parse: parse (mode 2, JSON + validation report)")

    config = json.dumps(PARSE_CONFIG)
    output, offset = ef.parse(SAMPLE_EDI_INVALID, ef.ParseMode.JSON_VALIDATE, config)
    print(f"  {len(output)} bytes total, validation starts at offset {offset}")
    print(f"  validation -> {preview(output[offset:])}")


def demo_parse_ack() -> None:
    """parse in mode 3"""
    section("Parse: parse (mode 3, JSON + validation + acknowledgment)")

    config = json.dumps(PARSE_CONFIG)
    output, offset = ef.parse(SAMPLE_EDI, ef.ParseMode.JSON_VALIDATE_ACK, config)
    print(f"  {len(output)} bytes total, report starts at offset {offset}")
    print(f"  report -> {preview(output[offset:], 600)}")
    
def demo_parse_ack_invalid() -> None:
    """parse in mode 3"""
    section("Parse: parse (mode 3, JSON + validation + acknowledgment)")

    config = json.dumps(PARSE_CONFIG)
    output, offset = ef.parse(SAMPLE_EDI_INVALID, ef.ParseMode.JSON_VALIDATE_ACK, config)
    print(f"  {len(output)} bytes total, report starts at offset {offset}")
    print(f"  report -> {preview(output[offset:], 600)}")


def demo_split() -> None:
    """start_split, split, get_result"""
    section("Split: start_split, split, get_result")

    ef.start_split(SAMPLE_EDI, ef.ParseMode.JSON, json.dumps(SPLIT_CONFIG))
    step = 0
    while True:
        size, offset, is_last = ef.split()
        step += 1
        payload = ef.get_result(size) if size > 0 else b""
        text = payload.decode("utf-8", errors="replace")
        print(f"  step {step}: size={size} offset={offset} last={is_last}")
        if payload:
            print(f"    {preview(text, 160)}")
        if is_last:
            break


def demo_build(parsed_json: str) -> str:
    """build"""
    section("Build: build")

    edi = ef.build(parsed_json, postfix="\r\n")
    print(f"  {len(edi)} bytes of X12")
    print("  " + edi.replace("\r\n", "\n  ").rstrip())
    return edi


def demo_merge(parsed_json: str) -> None:
    """start_merge, merge, get_result"""
    section("Merge: start_merge, merge, get_result")

    ef.start_merge(parsed_json)
    count = 0
    while True:
        size = ef.merge()
        if size == 0:
            break
        segment = ef.get_result(size).decode("utf-8", errors="replace")
        count += 1
        print(f"  segment {count:>2}: {segment}")
    print(f"  merge produced {count} segments")


def demo_iterators(parsed_json: str) -> None:
    """iter_split, iter_merge convenience wrappers"""
    section("Convenience wrappers: iter_split, iter_merge")

    parts = list(ef.iter_split(SAMPLE_EDI, ef.ParseMode.JSON, json.dumps(SPLIT_CONFIG)))
    print(f"  iter_split -> {len(parts)} payloads, sizes {[len(p) for p, _, _ in parts]}")

    segments = list(ef.iter_merge(parsed_json))
    print(f"  iter_merge -> {len(segments)} segments")


def demo_models() -> None:
    """add_model, count_models, remove_model, clear_models"""
    section("Models by value: add_model, count_models, remove_model, clear_models")

    model = MODEL_837P_PATH.read_bytes()
    ef.add_model(model)
    print(f"  add_model <- {MODEL_837P_PATH.relative_to(ROOT)} (no key: added under each message's keys)")
    ef.add_model(model, "837:005010X222A1:ACME")
    print("  add_model <- the same model under the key 837:005010X222A1:ACME")
    print(f"  count_models -> {ef.count_models()}")
    ef.remove_model("837:005010X222A1:ACME")
    print(f"  remove_model(837:005010X222A1:ACME) -> count_models {ef.count_models()}")
    try:
        ef.remove_model("850")
    except ef.EdiFabricError as exc:
        print(f"  remove_model(850) -> {exc.code} {exc.message}")


def demo_typed_numbers() -> str:
    """parse with typed numbers, build_with_models"""
    section("Typed numbers: parse with json.typed_numbers, build_with_models")

    config = json.dumps({"json": {"typed_numbers": True}})
    output, _ = ef.parse(SAMPLE_EDI, ef.ParseMode.JSON, config)
    print(f"  R and Nn elements are JSON numbers: {preview(output, 300)}")
    edi = ef.build_with_models(output, postfix=os.linesep)
    print(f"  build_with_models -> {len(edi)} bytes of X12, by the model of each transaction")
    print(preview(edi, 400))
    return output


def demo_parse_stream(log_dir: Path) -> None:
    """parse_stream"""
    section("Streaming parse: parse_stream to a file")

    path = log_dir / "837p.json"
    with open(path, "wb") as file:
        length, offset = ef.parse_stream(SAMPLE_EDI, file, ef.ParseMode.JSON_VALIDATE, json.dumps(PARSE_CONFIG))
    print(f"  parse_stream -> {length} bytes written to {path}, validation from offset {offset}")

    blocks = []
    ef.parse_stream(SAMPLE_EDI, blocks.append)
    print(f"  parse_stream to a callable -> {len(blocks)} blocks, {sum(len(b) for b in blocks)} bytes")
    path.unlink()


def demo_sessions(typed_json: str) -> None:
    """open_split, open_merge, open_merge_with_models"""
    section("Sessions: open_split on two threads, open_merge, open_merge_with_models")

    results = {}

    def split(name: str) -> None:
        with ef.open_split(SAMPLE_EDI, ef.ParseMode.JSON, json.dumps(SPLIT_CONFIG)) as session:
            results[name] = [len(payload) for payload, _, _ in session]

    threads = [threading.Thread(target=split, args=(name,)) for name in ("thread 1", "thread 2")]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    for name, sizes in results.items():
        print(f"  open_split on {name} -> {len(sizes)} payloads, sizes {sizes}")

    parsed, _ = ef.parse(SAMPLE_EDI, ef.ParseMode.JSON)
    with ef.open_merge(parsed) as session:
        print(f"  open_merge -> {sum(1 for _ in session)} segments")
    with ef.open_merge_with_models(typed_json) as session:
        segments = list(session)
    print(f"  open_merge_with_models (typed numbers) -> {len(segments)} segments, first {segments[0].decode()!r}")


def demo_teardown() -> None:
    """clear_cache, shutdown_logger"""
    section("Teardown: clear_cache, shutdown_logger")

    ef.clear_cache()
    print("  clear_cache -> map, models, license, sessions, stream state and results reset")
    ef.shutdown_logger()
    print("  shutdown_logger -> logger stopped")


def main() -> int:
    parser = argparse.ArgumentParser(description="ediFabric Native X12: every ABI function")
    parser.add_argument("--serial", help="license serial (default: EDIFABRIC_SERIAL or the free plan serial)")
    parser.add_argument("--lib", help="path to edifabric-x12-tools.dll/.so/.dylib or its folder")
    parser.add_argument(
        "--skip-network",
        action="store_true",
        help="skip ensure_token and get_token, authorize with set_serial only",
    )
    args = parser.parse_args()

    serial = args.serial or os.environ.get("EDIFABRIC_SERIAL") or DEFAULT_SERIAL

    section("Load: load_library")
    library = ef.load_library(args.lib)
    print(f"  loaded {library._name}")

    demo_errors()

    exit_code = 0
   
    try:
            demo_logging("edifabric.log")

            try:
                # ensure_token licenses the process on every plan: Community and the demo serial are checked
                # online on every operation, and Developer, Enterprise and Perpetual get a cached token.
                ef.ensure_token(serial, 3600)
                print("  ensure_token -> ok")
                
                demo_set_local_map()

                parsed_json = demo_parse()
                
                demo_set_online_map()
                
                demo_parse_validate()
                demo_parse_ack()
                demo_parse_ack_invalid()
                demo_split()
                demo_build(parsed_json)
                demo_merge(parsed_json)
                demo_iterators(parsed_json)

                # Native 2.0.0
                demo_models()
                typed_json = demo_typed_numbers()
                demo_parse_stream(ROOT)
                demo_sessions(typed_json)
                ef.clear_models()
                print("  clear_models -> the models added are removed; the map stays")
            except ef.EdiFabricError as exc:
                print(f"\n{exc}", file=sys.stderr)
                print(
                    "Check that the serial is valid and that MAP/Map.json resolves the "
                    "transaction set to a local model file under MAP/.",
                    file=sys.stderr,
                )
                
                exit_code = 1
            else:
                demo_teardown()
    finally:
            # Release the log file before TemporaryDirectory deletes it (Windows).
            # On the success path demo_teardown already shut the logger down.
            try:
                ef.shutdown_logger()
            except ef.EdiFabricError:
                pass
            

    if exit_code:
        return exit_code

    section("Finished")
    print("Every entry point in c-abi-edifabric_x12_tools.h was called.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
