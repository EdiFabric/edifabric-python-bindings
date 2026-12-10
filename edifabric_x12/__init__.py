"""
Python ctypes bindings for ediFabric Native X12 (see c-abi-edifabric_x12_tools.h).

Load the platform shared library (edifabric-x12-tools.dll / .so / .dylib) and call
the wrappers below. All payloads cross the boundary as UTF-8 byte buffers.
Native return codes: 0 = success, 1 = InsufficientCapacity (grow-and-retry),
anything else is an error whose message comes from get_error.

The wrappers handle grow-and-retry internally and raise EdiFabricError on failure.

Native 2.0.0 added models by value (add_model), build_with_models, parse_stream, and
split and merge sessions (open_split, open_merge) that can run on several threads at once.
"""

from __future__ import annotations

import ctypes
import os
import sys
from enum import IntEnum
from pathlib import Path
from typing import Any, Callable, Iterator, List, Optional, Tuple, Union

BytesLike = Union[bytes, bytearray, memoryview, str]

SUCCESS = 0
INSUFFICIENT_CAPACITY = 1


class ParseMode(IntEnum):
    """mode argument for parse / start_split."""

    JSON = 1
    JSON_VALIDATE = 2
    JSON_VALIDATE_ACK = 3

class LogLevel(IntEnum):
    """min_level argument for init_logger."""

    TRACE = 0
    DEBUG = 1
    INFORMATION = 2
    WARNING = 3
    ERROR = 4
    ALL = 5


class ErrorCode(IntEnum):
    """Library-level error codes. Validation codes come from the engine."""

    SUCCESS = 0
    INSUFFICIENT_CAPACITY = 1
    UNKNOWN = 501
    NO_CONNECTION = 502
    MODEL_MAP_INVALID = 503
    INCORRECT_INPUT = 611
    LOGGER_INITIALIZATION = 612
    MAP_DESERIALIZATION = 613
    INCORRECT_CAPACITY = 614
    MAP_NOT_SET = 615
    INCORRECT_MODE = 616
    NO_JSON = 617
    VALIDATION_UNAVAILABLE = 618
    VALIDATION_SERIALIZATION = 619
    INCORRECT_TOKEN = 620
    CONFIG_DESERIALIZATION = 621
    SPLIT_SEGMENT_ID_MISSING = 622
    SPLIT_NOT_STARTED = 623
    NO_RESULT = 624
    RESULT_SIZE_MISMATCH = 625
    MERGE_NOT_STARTED = 626
    INCORRECT_OUTPUT_POINTER = 627
    INCORRECT_SERIAL = 628
    LICENSE_NOT_INSTALLED = 629
    APP_VERSION_EXCEEDED = 630
    TOKEN_EXPIRED = 631
    TOKEN_MISSING = 632
    MAX_LICENSES_EXCEEDED = 633
    LICENSE_SNAPSHOT_MISSING = 634
    LICENSE_NOT_SET = 635
    RATE_EXCEEDED = 636
    INVALID_JSON = 637
    INCORRECT_LICENSE = 638
    LICENSE_QUOTA_EXCEEDED = 639
    LICENSE_SERVER_UNREACHABLE = 640
    MODEL_INCORRECT = 641
    MODEL_NOT_FOUND = 642
    SESSION_NOT_FOUND = 643
    OUTPUT_ABORTED = 644


class EdiFabricError(RuntimeError):
    """Raised when a native call returns a non-zero status code."""

    def __init__(self, code: int, message: str, api: str = "") -> None:
        self.code = code
        self.message = message
        self.api = api
        prefix = f"{api}: " if api else ""
        super().__init__(f"{prefix}error {code}: {message}")


_LIB: Optional[ctypes.CDLL] = None
_HAS_FREE_ERROR = False

# parse_stream's callback: int write(const unsigned char* data, int length, void* state).
_WRITE_FN = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p)

# The exports added in Native 2.0.0. A 1.x library loads without them; calling one raises.
_V2_EXPORTS = (
    "add_model", "remove_model", "clear_models", "count_models", "build_with_models", "parse_stream",
    "split_open", "split_next", "merge_open", "merge_open_with_models", "merge_next", "session_result",
    "session_close",
)


# ---------------------------------------------------------------------------
# Library loading
# ---------------------------------------------------------------------------

def _library_filename() -> str:
    if sys.platform.startswith("win"):
        return "edifabric-x12-tools.dll"
    if sys.platform == "darwin":
        return "edifabric-x12-tools.dylib"
    return "edifabric-x12-tools.so"


def _candidates(explicit: Optional[Union[str, Path]]) -> List[Path]:
    name = _library_filename()
    found: List[Path] = []
    env = os.environ.get("EDIFABRIC_X12_LIB")
    if explicit:
        path = Path(explicit)
        found.append(path / name if path.is_dir() else path)
    if env:
        path = Path(env)
        found.append(path / name if path.is_dir() else path)
    here = Path(__file__).resolve().parent
    found.extend([here / name, here.parent / name, Path.cwd() / name])
    return found


def _bind(lib: ctypes.CDLL) -> None:
    global _HAS_FREE_ERROR

    c_int_p = ctypes.POINTER(ctypes.c_int)
    c_int64_p = ctypes.POINTER(ctypes.c_int64)
    c_ubyte_p = ctypes.POINTER(ctypes.c_ubyte)
    # Buffers are declared as c_void_p so both string buffers and None are accepted.
    buf = ctypes.c_void_p

    signatures = {
        "init_logger": ([buf, ctypes.c_int, ctypes.c_int], ctypes.c_int),
        "shutdown_logger": ([], ctypes.c_int),
        "clear_cache": ([], ctypes.c_int),
        "ensure_token": ([buf, ctypes.c_int, ctypes.c_int], ctypes.c_int),
        "get_app_version": ([c_int_p], ctypes.c_int),
        "get_token": ([buf, ctypes.c_int, buf, ctypes.c_int, c_int_p], ctypes.c_int),
        "validate_token": ([buf, ctypes.c_int], ctypes.c_int),
        "set_token": ([buf, ctypes.c_int], ctypes.c_int),
        "get_token_expiration": ([c_int64_p], ctypes.c_int),
        "set_serial": ([buf, ctypes.c_int], ctypes.c_int),
        "set_map": ([buf, ctypes.c_int], ctypes.c_int),
        "parse": (
            [buf, ctypes.c_int, ctypes.c_int, buf, ctypes.c_int, buf, ctypes.c_int, c_int_p, c_int_p],
            ctypes.c_int,
        ),
        "start_split": ([buf, ctypes.c_int, ctypes.c_int, buf, ctypes.c_int], ctypes.c_int),
        "split": ([c_int_p, c_int_p, c_ubyte_p], ctypes.c_int),
        "build": ([buf, ctypes.c_int, ctypes.c_char_p, buf, ctypes.c_int, c_int_p], ctypes.c_int),
        "start_merge": ([buf, ctypes.c_int], ctypes.c_int),
        "merge": ([c_int_p], ctypes.c_int),
        "get_result": ([buf, ctypes.c_int], ctypes.c_int),
        "get_error": ([ctypes.c_int], ctypes.c_void_p),
        "add_model": ([buf, ctypes.c_int, buf, ctypes.c_int], ctypes.c_int),
        "remove_model": ([buf, ctypes.c_int], ctypes.c_int),
        "clear_models": ([], ctypes.c_int),
        "count_models": ([], ctypes.c_int),
        "build_with_models": (
            [buf, ctypes.c_int, ctypes.c_char_p, buf, ctypes.c_int, buf, ctypes.c_int, c_int_p],
            ctypes.c_int,
        ),
        "parse_stream": (
            [buf, ctypes.c_int, ctypes.c_int, buf, ctypes.c_int, _WRITE_FN, ctypes.c_void_p, c_int64_p, c_int64_p],
            ctypes.c_int,
        ),
        "split_open": ([buf, ctypes.c_int, ctypes.c_int, buf, ctypes.c_int, c_int64_p], ctypes.c_int),
        "split_next": ([ctypes.c_int64, c_int_p, c_int_p, c_ubyte_p], ctypes.c_int),
        "merge_open": ([buf, ctypes.c_int, c_int64_p], ctypes.c_int),
        "merge_open_with_models": ([buf, ctypes.c_int, buf, ctypes.c_int, c_int64_p], ctypes.c_int),
        "merge_next": ([ctypes.c_int64, c_int_p], ctypes.c_int),
        "session_result": ([ctypes.c_int64, buf, ctypes.c_int], ctypes.c_int),
        "session_close": ([ctypes.c_int64], ctypes.c_int),
    }
    for name, (argtypes, restype) in signatures.items():
        if name in _V2_EXPORTS and not hasattr(lib, name):
            continue
        fn = getattr(lib, name)
        fn.argtypes = argtypes
        fn.restype = restype

    _HAS_FREE_ERROR = hasattr(lib, "free_error")
    if _HAS_FREE_ERROR:
        lib.free_error.argtypes = [ctypes.c_void_p]
        lib.free_error.restype = None


def load_library(path: Optional[Union[str, Path]] = None) -> ctypes.CDLL:
    """
    Load and bind the native library.

    path may be the library file or the folder containing it. When omitted, the
    EDIFABRIC_X12_LIB variable, this module's folder, its parent, and the current
    working directory are tried in that order. Cached after the first success.
    """
    global _LIB
    if _LIB is not None and path is None:
        return _LIB

    last_error: Optional[OSError] = None
    for candidate in _candidates(path):
        if not candidate.is_file():
            continue
        try:
            lib = ctypes.CDLL(str(candidate))
        except OSError as exc:
            last_error = exc
            continue
        _bind(lib)
        _LIB = lib
        return lib

    tried = ", ".join(str(p) for p in _candidates(path))
    raise FileNotFoundError(
        f"Could not load {_library_filename()}. Tried: {tried}. Last error: {last_error}"
    )


def _lib() -> ctypes.CDLL:
    return _LIB if _LIB is not None else load_library()


def _v2(name: str) -> Any:
    """Return a Native 2.0.0 export, or raise when the loaded library is older."""
    lib = _lib()
    if not hasattr(lib, name):
        raise RuntimeError(f"{name} needs ediFabric Native 2.0.0 or later; the loaded library is older.")
    return getattr(lib, name)


# ---------------------------------------------------------------------------
# Buffer / error helpers
# ---------------------------------------------------------------------------

def _utf8(data: Optional[BytesLike]) -> Tuple[Optional[ctypes.Array], int]:
    """Return (buffer, length); (None, 0) for None so the ABI receives a null pointer."""
    if data is None:
        return None, 0
    if isinstance(data, str):
        raw = data.encode("utf-8")
    elif isinstance(data, (bytearray, memoryview)):
        raw = bytes(data)
    else:
        raw = data
    return ctypes.create_string_buffer(raw, len(raw)), len(raw)


def _crt_free(pointer: int) -> None:
    """Fallback for builds that do not export free_error."""
    names = ("ucrtbase", "msvcrt") if sys.platform.startswith("win") else (None,)
    for name in names:
        try:
            crt = ctypes.CDLL(name)
        except OSError:
            continue
        crt.free.argtypes = [ctypes.c_void_p]
        crt.free.restype = None
        crt.free(pointer)
        return


def free_error(pointer: int) -> None:
    """
    Release a string returned by the raw get_error export.

    get_error() below already does this; call free_error only when you invoke the
    raw export yourself.
    """
    if not pointer:
        return
    if _HAS_FREE_ERROR:
        _lib().free_error(pointer)
    else:
        _crt_free(pointer)


def get_error(error_code: int) -> str:
    """Return the message for an error code, releasing the native string."""
    pointer = _lib().get_error(int(error_code))
    if not pointer:
        return f"Unknown error {error_code}"
    try:
        value = ctypes.cast(pointer, ctypes.c_char_p).value
        return value.decode("utf-8", errors="replace") if value else f"Unknown error {error_code}"
    finally:
        free_error(pointer)


def check(rc: int, api: str = "") -> None:
    """Raise EdiFabricError unless rc is SUCCESS."""
    if rc != SUCCESS:
        raise EdiFabricError(rc, get_error(rc), api)


def _with_growth(capacity: int, api: str, call: Callable[[ctypes.Array, int, ctypes.c_int], int]) -> bytes:
    """Run a grow-and-retry output call; call(buffer, capacity, out_length) -> rc."""
    capacity = max(1, int(capacity))
    out_length = ctypes.c_int(0)
    while True:
        buffer = ctypes.create_string_buffer(capacity)
        rc = call(buffer, capacity, out_length)
        if rc == INSUFFICIENT_CAPACITY:
            capacity = out_length.value if out_length.value > capacity else capacity * 2
            continue
        check(rc, api)
        return buffer.raw[: out_length.value]


# ---------------------------------------------------------------------------
# Lifecycle and logging
# ---------------------------------------------------------------------------

def init_logger(path: BytesLike, min_level: int = LogLevel.INFORMATION) -> None:
    """Write a log file at path; min_level is 0=Trace through 4=Error."""
    buffer, length = _utf8(path)
    check(_lib().init_logger(buffer, length, int(min_level)), "init_logger")


def shutdown_logger() -> None:
    """Flush and stop the logger."""
    check(_lib().shutdown_logger(), "shutdown_logger")


def clear_cache() -> None:
    """Reset the model map and added models, split/merge state and sessions, last result, license, and logger. Call it when nothing else is running."""
    check(_lib().clear_cache(), "clear_cache")


# ---------------------------------------------------------------------------
# Licensing
# ---------------------------------------------------------------------------

def ensure_token(serial: BytesLike, seconds: int) -> None:
    """
    Cache a token for runtime authorization against the license server.

    Retrieves a new token if the cached token expires within the specified
    number of seconds.
    """
    buffer, length = _utf8(serial)
    check(_lib().ensure_token(buffer, length, int(seconds)), "ensure_token")


def get_app_version() -> int:
    """Return the library application version."""
    version = ctypes.c_int(0)
    check(_lib().get_app_version(ctypes.byref(version)), "get_app_version")
    return version.value


def get_token(serial: BytesLike, capacity: int = 4096) -> str:
    """Fetch a signed license token for the serial. Requires internet access."""
    serial_buffer, serial_length = _utf8(serial)

    def call(buffer: ctypes.Array, cap: int, out_length: ctypes.c_int) -> int:
        return _lib().get_token(serial_buffer, serial_length, buffer, cap, ctypes.byref(out_length))

    return _with_growth(capacity, "get_token", call).decode("utf-8")


def validate_token(token: BytesLike) -> None:
    """Validate a token without caching it."""
    buffer, length = _utf8(token)
    check(_lib().validate_token(buffer, length), "validate_token")


def set_token(token: BytesLike) -> None:
    """Cache a token for this process."""
    buffer, length = _utf8(token)
    check(_lib().set_token(buffer, length), "set_token")


def get_token_expiration() -> int:
    """Return token expiry as .NET UTC ticks; 0 when no token is set."""
    expiration = ctypes.c_int64(0)
    check(_lib().get_token_expiration(ctypes.byref(expiration)), "get_token_expiration")
    return int(expiration.value)


def set_serial(serial: BytesLike) -> None:
    """Cache a serial for runtime authorization against the license server."""
    buffer, length = _utf8(serial)
    check(_lib().set_serial(buffer, length), "set_serial")


# ---------------------------------------------------------------------------
# Model map
# ---------------------------------------------------------------------------

def set_map(map_json: BytesLike) -> None:
    """Load the template map JSON. Call once before parse or start_split."""
    buffer, length = _utf8(map_json)
    check(_lib().set_map(buffer, length), "set_map")


# ---------------------------------------------------------------------------
# Parse, split, build, merge
# ---------------------------------------------------------------------------

def parse(
    edi: BytesLike,
    mode: int = ParseMode.JSON,
    config: Optional[BytesLike] = None,
    capacity: Optional[int] = None,
) -> Tuple[str, int]:
    """
    Parse a whole interchange and return (output, offset).

    offset is 0 for mode 1; for modes 2 and 3 it marks where the validation and
    acknowledgment section begins inside output.

    config is the ParseConfig JSON; {"json": {"typed_numbers": true}} writes the R and Nn
    elements as JSON numbers (build those back with build_with_models).

    Without capacity, the library is asked for the output's size first and keeps the output,
    so the second call only copies it. With capacity, the output buffer starts at that size.
    """
    input_buffer, input_length = _utf8(edi)
    config_buffer, config_length = _utf8(config)
    out_length = ctypes.c_int(0)
    out_offset = ctypes.c_int(0)

    if capacity is None:
        rc = _lib().parse(
            input_buffer,
            input_length,
            int(mode),
            config_buffer,
            config_length,
            None,
            0,
            ctypes.byref(out_length),
            ctypes.byref(out_offset),
        )
        if rc == SUCCESS:
            return "", out_offset.value
        if rc != INSUFFICIENT_CAPACITY:
            check(rc, "parse")
    cap = capacity if capacity is not None else max(1, out_length.value)

    while True:
        buffer = ctypes.create_string_buffer(cap)
        rc = _lib().parse(
            input_buffer,
            input_length,
            int(mode),
            config_buffer,
            config_length,
            buffer,
            cap,
            ctypes.byref(out_length),
            ctypes.byref(out_offset),
        )
        if rc == INSUFFICIENT_CAPACITY:
            cap = out_length.value if out_length.value > cap else cap * 2
            continue
        check(rc, "parse")
        return buffer.raw[: out_length.value].decode("utf-8"), out_offset.value


def start_split(
    edi: BytesLike,
    mode: int = ParseMode.JSON,
    config: Optional[BytesLike] = None,
) -> None:
    """Begin a streaming split. config must contain a split section with segment_id."""
    input_buffer, input_length = _utf8(edi)
    config_buffer, config_length = _utf8(config)
    check(
        _lib().start_split(input_buffer, input_length, int(mode), config_buffer, config_length),
        "start_split",
    )


def split() -> Tuple[int, int, bool]:
    """
    Advance the split stream and return (size, offset, is_last).

    Fetch the payload with get_result(size) whenever size is greater than zero.
    """
    size = ctypes.c_int(0)
    offset = ctypes.c_int(0)
    last = ctypes.c_ubyte(0)
    check(
        _lib().split(ctypes.byref(size), ctypes.byref(offset), ctypes.byref(last)),
        "split",
    )
    return size.value, offset.value, bool(last.value)


def build(
    json_text: BytesLike,
    postfix: Optional[str] = None,
    capacity: Optional[int] = None,
) -> str:
    """
    Build X12 EDI from transaction-set JSON.

    postfix is appended after each segment terminator, for example "\\r\\n".
    Pass None for compact single-line output.
    """
    input_buffer, input_length = _utf8(json_text)
    postfix_bytes = postfix.encode("utf-8") if postfix is not None else None
    cap = capacity if capacity is not None else max(4096, input_length)

    def call(buffer: ctypes.Array, current: int, out_length: ctypes.c_int) -> int:
        return _lib().build(
            input_buffer, input_length, postfix_bytes, buffer, current, ctypes.byref(out_length)
        )

    return _with_growth(cap, "build", call).decode("utf-8")


def build_with_models(
    json_text: BytesLike,
    postfix: Optional[str] = None,
    model: Optional[BytesLike] = None,
    capacity: Optional[int] = None,
) -> str:
    """
    Build X12 EDI from JSON by the model of each transaction (Native 2.0.0).

    The models are found as parse finds them (set_map, add_model), from each transaction's
    ST and the GS and ISA it's in, or by model, a map's model name. JSON with typed numbers
    (parse with {"json": {"typed_numbers": true}}) must be built with this, not build.
    """
    fn = _v2("build_with_models")
    input_buffer, input_length = _utf8(json_text)
    model_buffer, model_length = _utf8(model)
    postfix_bytes = postfix.encode("utf-8") if postfix is not None else None
    cap = capacity if capacity is not None else max(4096, input_length)

    def call(buffer: ctypes.Array, current: int, out_length: ctypes.c_int) -> int:
        return fn(
            input_buffer, input_length, postfix_bytes, model_buffer, model_length, buffer, current,
            ctypes.byref(out_length),
        )

    return _with_growth(cap, "build_with_models", call).decode("utf-8")


def start_merge(json_text: BytesLike) -> None:
    """Begin a streaming merge from a full interchange JSON document."""
    buffer, length = _utf8(json_text)
    check(_lib().start_merge(buffer, length), "start_merge")


def merge() -> int:
    """Return the size of the next segment, or 0 at the end of the stream."""
    size = ctypes.c_int(0)
    check(_lib().merge(ctypes.byref(size)), "merge")
    return size.value


def get_result(size: int) -> bytes:
    """Copy the last split or merge result. size must match the reported size."""
    if size < 0:
        raise ValueError("size must be zero or greater")
    buffer = ctypes.create_string_buffer(size)
    check(_lib().get_result(buffer, size), "get_result")
    return buffer.raw[:size]


# ---------------------------------------------------------------------------
# Models by value (Native 2.0.0)
# ---------------------------------------------------------------------------

def add_model(model: BytesLike, key: Optional[BytesLike] = None) -> None:
    """
    Add a model (Native JSON) by value, as well as or instead of the map.

    key is a map key ("850", "850:004010", "837:005010X222A1:sender", ...). Without one the
    model is added under {transaction}:{version} and {transaction}:{model} of each of its
    messages. The model is copied; a key added already is replaced. A parse or split looks
    for its model in the models added first, then in the map. Raises 641 (MODEL_INCORRECT)
    when the JSON isn't a model or has nothing to map it by.
    """
    fn = _v2("add_model")
    key_buffer, key_length = _utf8(key)
    model_buffer, model_length = _utf8(model)
    check(fn(key_buffer, key_length, model_buffer, model_length), "add_model")


def remove_model(key: BytesLike) -> None:
    """Remove the model added under key; 642 (MODEL_NOT_FOUND) when there's none."""
    fn = _v2("remove_model")
    key_buffer, key_length = _utf8(key)
    check(fn(key_buffer, key_length), "remove_model")


def clear_models() -> None:
    """Remove every model added with add_model; the map stays."""
    check(_v2("clear_models")(), "clear_models")


def count_models() -> int:
    """Return the number of keys models were added under."""
    return int(_v2("count_models")())


# ---------------------------------------------------------------------------
# Streaming parse (Native 2.0.0)
# ---------------------------------------------------------------------------

Sink = Union[Callable[[bytes], Any], Any]


def parse_stream(
    edi: BytesLike,
    output: Sink,
    mode: int = ParseMode.JSON,
    config: Optional[BytesLike] = None,
) -> Tuple[int, int]:
    """
    Parse a whole interchange, giving the output to output as it's made, in blocks.

    output is a binary file-like object (anything with write(bytes)) or a callable that
    takes bytes. Nothing is kept in memory, so this suits large files written to a file or
    a response. Returns (length, offset): the total bytes written, and for modes 2 and 3 where
    the validation section begins. An exception raised by output stops the parse and is
    raised again here.
    """
    fn = _v2("parse_stream")
    write = output.write if hasattr(output, "write") else output
    input_buffer, input_length = _utf8(edi)
    config_buffer, config_length = _utf8(config)
    failure: List[BaseException] = []

    def on_block(data: int, length: int, _state: int) -> int:
        try:
            write(ctypes.string_at(data, length))
            return 0
        except BaseException as exc:  # never unwind into the native library
            failure.append(exc)
            return 1

    callback = _WRITE_FN(on_block)  # kept alive until the call returns
    out_length = ctypes.c_int64(0)
    out_offset = ctypes.c_int64(0)
    rc = fn(
        input_buffer, input_length, int(mode), config_buffer, config_length, callback, None,
        ctypes.byref(out_length), ctypes.byref(out_offset),
    )
    if failure:
        raise failure[0]
    check(rc, "parse_stream")
    return out_length.value, out_offset.value


# ---------------------------------------------------------------------------
# Split and merge sessions (Native 2.0.0)
# ---------------------------------------------------------------------------

class _Session:
    """A split or merge of its own. Use one session from one thread at a time."""

    def __init__(self, handle: int) -> None:
        self._handle: Optional[int] = handle

    @property
    def handle(self) -> int:
        if self._handle is None:
            raise ValueError("the session is closed")
        return self._handle

    def _result(self, size: int) -> bytes:
        buffer = ctypes.create_string_buffer(size)
        check(_v2("session_result")(self.handle, buffer, size), "session_result")
        return buffer.raw[:size]

    def close(self) -> None:
        """Release the session. Closing it again does nothing."""
        handle, self._handle = self._handle, None
        if handle is not None and _LIB is not None:
            rc = _LIB.session_close(handle)
            if rc not in (SUCCESS, ErrorCode.SESSION_NOT_FOUND):
                check(rc, "session_close")

    def __enter__(self):
        return self

    def __exit__(self, *exc_info: Any) -> None:
        self.close()

    def __del__(self) -> None:
        try:
            self.close()
        except Exception:
            pass


class SplitSession(_Session):
    """A split opened with open_split. Iterate it for (payload, offset, is_last)."""

    def next(self) -> Tuple[bytes, int, bool]:
        """Advance one step and return (payload, offset, is_last); payload is b"" on steps without data."""
        size = ctypes.c_int(0)
        offset = ctypes.c_int(0)
        last = ctypes.c_ubyte(0)
        check(
            _v2("split_next")(self.handle, ctypes.byref(size), ctypes.byref(offset), ctypes.byref(last)),
            "split_next",
        )
        payload = self._result(size.value) if size.value > 0 else b""
        return payload, offset.value, bool(last.value)

    def __iter__(self) -> Iterator[Tuple[bytes, int, bool]]:
        while True:
            payload, offset, is_last = self.next()
            if payload:
                yield payload, offset, is_last
            if is_last:
                break


class MergeSession(_Session):
    """A merge opened with open_merge or open_merge_with_models. Iterate it for X12 segments."""

    def next(self) -> Optional[bytes]:
        """Return the next segment, or None at the end."""
        size = ctypes.c_int(0)
        check(_v2("merge_next")(self.handle, ctypes.byref(size)), "merge_next")
        return self._result(size.value) if size.value > 0 else None

    def __iter__(self) -> Iterator[bytes]:
        while True:
            segment = self.next()
            if segment is None:
                break
            yield segment


def open_split(
    edi: BytesLike,
    mode: int = ParseMode.JSON,
    config: Optional[BytesLike] = None,
) -> SplitSession:
    """
    Open a split session. config must contain a split section with segment_id.

    Unlike start_split, any number of sessions can be open at once, on different threads.
    Close it (or use it in a with block) when done.
    """
    fn = _v2("split_open")
    input_buffer, input_length = _utf8(edi)
    config_buffer, config_length = _utf8(config)
    handle = ctypes.c_int64(0)
    check(fn(input_buffer, input_length, int(mode), config_buffer, config_length, ctypes.byref(handle)), "split_open")
    return SplitSession(handle.value)


def open_merge(json_text: BytesLike) -> MergeSession:
    """Open a merge session from a full interchange JSON document."""
    fn = _v2("merge_open")
    buffer, length = _utf8(json_text)
    handle = ctypes.c_int64(0)
    check(fn(buffer, length, ctypes.byref(handle)), "merge_open")
    return MergeSession(handle.value)


def open_merge_with_models(json_text: BytesLike, model: Optional[BytesLike] = None) -> MergeSession:
    """Open a merge session that builds by the models, as build_with_models does."""
    fn = _v2("merge_open_with_models")
    buffer, length = _utf8(json_text)
    model_buffer, model_length = _utf8(model)
    handle = ctypes.c_int64(0)
    check(fn(buffer, length, model_buffer, model_length, ctypes.byref(handle)), "merge_open_with_models")
    return MergeSession(handle.value)


# ---------------------------------------------------------------------------
# Convenience iterators
# ---------------------------------------------------------------------------

def iter_split(
    edi: BytesLike,
    mode: int = ParseMode.JSON,
    config: Optional[BytesLike] = None,
) -> Iterator[Tuple[bytes, int, bool]]:
    """Yield (payload, offset, is_last) for every split step that produces data."""
    start_split(edi, mode, config)
    while True:
        size, offset, is_last = split()
        if size > 0:
            yield get_result(size), offset, is_last
        if is_last:
            break


def iter_merge(json_text: BytesLike) -> Iterator[bytes]:
    """Yield each X12 segment produced by a merge stream."""
    start_merge(json_text)
    while True:
        size = merge()
        if size == 0:
            break
        yield get_result(size)
