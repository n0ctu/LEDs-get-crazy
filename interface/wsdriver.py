# Python side of the ws_spi driver (driver/ws_spi.c).
#
#   strip = Strip('/dev/spidev0.0', chip='ws2815')
#   strip = Strip('/dev/spidev0.0', chip='ws2812b', t1h_ns=850)
#   strip = Strip('/dev/spidev0.0', t0h_ns=300, t1h_ns=900, period_ns=1250, reset_us=300)
#   strip.write(frame_bytes)
#   strip.close()

import ctypes
import os

LIB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'driver', 'libws_spi.so')

TIMING_FIELDS = ('t0h_ns', 't1h_ns', 'period_ns', 'reset_us')


class DriverError(Exception):
    pass


class _Timing(ctypes.Structure):
    _fields_ = [(name, ctypes.c_uint32) for name in TIMING_FIELDS]

    def as_dict(self):
        return {name: getattr(self, name) for name in TIMING_FIELDS}


_lib = None

def _load():
    global _lib
    if _lib is None:
        try:
            lib = ctypes.CDLL(LIB_PATH)
        except OSError as e:
            raise DriverError("Cannot load {} ({}). Build it with 'make -C driver'.".format(LIB_PATH, e))

        lib.ws_preset.argtypes = [ctypes.c_char_p, ctypes.POINTER(_Timing)]
        lib.ws_preset.restype = ctypes.c_int
        lib.ws_preset_name.argtypes = [ctypes.c_int]
        lib.ws_preset_name.restype = ctypes.c_char_p
        lib.ws_plan.argtypes = [ctypes.POINTER(_Timing), ctypes.c_uint, ctypes.c_uint32,
                                ctypes.POINTER(_Timing), ctypes.POINTER(ctypes.c_uint), ctypes.POINTER(ctypes.c_uint32)]
        lib.ws_plan.restype = ctypes.c_int
        lib.ws_open.argtypes = [ctypes.c_char_p, ctypes.POINTER(_Timing), ctypes.c_uint, ctypes.c_uint32]
        lib.ws_open.restype = ctypes.c_void_p
        lib.ws_write.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_size_t]
        lib.ws_write.restype = ctypes.c_int
        lib.ws_close.argtypes = [ctypes.c_void_p]
        lib.ws_close.restype = None
        lib.ws_error.argtypes = []
        lib.ws_error.restype = ctypes.c_char_p
        _lib = lib
    return _lib


def _error():
    return DriverError(_load().ws_error().decode())


def presets():
    """Names of the built-in chip presets."""
    lib = _load()
    names = []
    while True:
        name = lib.ws_preset_name(len(names))
        if name is None:
            return names
        names.append(name.decode())


def timing(chip=None, **overrides):
    """Timing dict for a chip preset, with any of the four fields overridden."""
    lib = _load()
    t = _Timing()
    if chip is not None:
        if lib.ws_preset(chip.lower().encode(), ctypes.byref(t)) != 0:
            raise DriverError("Unknown chip '{}'. Known: {}".format(chip, ', '.join(presets())))
    result = t.as_dict()
    for name, value in overrides.items():
        if name not in TIMING_FIELDS:
            raise DriverError("Unknown timing field '{}'. Known: {}".format(name, ', '.join(TIMING_FIELDS)))
        if value is not None:
            result[name] = int(value)
    if chip is None and not all(result[name] for name in TIMING_FIELDS):
        raise DriverError("Without a chip preset, all of {} are needed.".format(', '.join(TIMING_FIELDS)))
    return result


def quantize(chip=None, k=0, spi_hz=0, **overrides):
    """What the driver would really put on the wire, without touching hardware."""
    lib = _load()
    wanted = _Timing(**timing(chip, **overrides))
    actual = _Timing()
    k_out = ctypes.c_uint()
    hz_out = ctypes.c_uint32()
    if lib.ws_plan(ctypes.byref(wanted), k, spi_hz, ctypes.byref(actual), ctypes.byref(k_out), ctypes.byref(hz_out)) != 0:
        raise _error()
    result = actual.as_dict()
    result['k'] = k_out.value
    result['spi_hz'] = hz_out.value
    return result


class Strip:
    """One LED strip (or matrix) on one SPI bus."""

    def __init__(self, device, chip=None, k=0, spi_hz=0, **overrides):
        self._lib = _load()
        self._handle = None
        self.device = device
        self.wanted = timing(chip, **overrides)
        self.actual = quantize(chip, k, spi_hz, **overrides)

        wanted = _Timing(**self.wanted)
        handle = self._lib.ws_open(device.encode(), ctypes.byref(wanted), k, spi_hz)
        if not handle:
            raise _error()
        self._handle = handle

    def write(self, data):
        """Send one frame. The bytes go out exactly as given."""
        if self._handle is None:
            raise DriverError("Strip is closed.")
        data = bytes(data)
        if self._lib.ws_write(self._handle, data, len(data)) != 0:
            raise _error()

    def close(self):
        if self._handle is not None:
            self._lib.ws_close(self._handle)
            self._handle = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def __del__(self):
        self.close()
