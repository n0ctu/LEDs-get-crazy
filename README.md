# LEDs-get-crazy
A tiny python program for Raspberry Pi and other SBCs to easily manage and interact with LED strips or LED matrices locally or over a network, configurable using yaml.

## Idea/Concept

This is a minimalistic UDP/LED interface that allows other programs or devices to control LED strips/matrices by simply sending byte arrays over UDP.

Additionally, it can be used to manage one or more LED strips or LED matrices and patch them together to create a single, bigger canvas. Other programs only need to know about the the total size of the canvas to interact with the LEDs. It does some rate limiting and automatic buffer-flushing to reduce the load on the SBC even when there's a lot of traffic incoming (\*cough\* at a hacker conference, for example).

### Protocol

The protocol is really simple. The UDP interface listens on a port (default 54321) and waits for datagrams consisting of byte arrays. Each three bytes represent a single pixel (RGB). To illuminate the first pixel in red, simply send a UDP datagram consisting of `\xff\x00\x00`. Send more bytes to illuminate more pixels.

### Driver

The LEDs are driven by a small C driver of our own (`driver/ws_spi.c`), no Neopixel library is needed. It uses the SPI bus to generate the signal: every LED bit is sent as a handful of SPI bits on the MOSI pin, so the timing comes from hardware and not from the scheduler. It only needs the generic Linux `spidev` interface.

## Requirements

- A board with an SPI bus available as `/dev/spidevX.Y`. Tested on Raspberry Pi 4 Model B
- The data line of the strip on the MOSI pin of that bus (GPIO10, physical pin 19, on a Raspberry Pi), through a 3.3 V to 5 V level shifter
- Linux operating system with systemd (tested on Raspbian, Bullseye, Bookworm and Trixie)
- Tested with Python >= 3.7.0

## Installation

1. Customize `config.yaml` to your needs. The file contains a few comments to help you get started. Also there's a fully-fledged example in `config.full-example.yaml`.
2. Simply run `./setup.sh` (no sudo) to install all the requirements needed, build the driver, apply the SPI settings and optionally setup a systemd service when asked. Reboot if the SPI settings were changed.
3. The service will immediately be started if the configuration is valid. You can check the status using `systemctl status ledsgc`. If you didn't setup a systemd service, simply run `sudo ./start-interface.sh` to start the program.
4. Send some UDP data to `127.0.0.1:54321`!

### SPI settings

On a Raspberry Pi `./setup.sh` offers to apply these. To do it by hand:

- `/boot/firmware/config.txt`: `dtparam=spi=on`, and a fixed core clock so the SPI clock does not drift: `core_freq=500` and `core_freq_min=500` on a Pi 4, `core_freq=250` on a Pi 3 (the Pi 3 value is untested).
- `/boot/firmware/cmdline.txt`: append `spidev.bufsiz=65536`. One frame has to fit into a single SPI transfer and the default of 4096 bytes is too small for more than a few hundred LEDs.

Each section needs its own SPI bus. Further buses can be enabled with overlays, e.g. `dtoverlay=spi3-1cs` on a Pi 4.

## Supported LEDs

Set `chip` per section in `config.yaml`. Only the WS2815 has been tested on real hardware so far, the others are derived from the datasheets.

| chip | t0h | t1h | bit period | tested |
|---|---|---|---|---|
| `ws2815` | 300 ns | 900 ns | 1250 ns | yes |
| `ws2813` | 375 ns | 875 ns | 1250 ns | no |
| `ws2812b` | 300 ns | 800 ns | 1250 ns | no |
| `ws2812` | 350 ns | 700 ns | 1250 ns | no |
| `ws2811` | 250 ns | 600 ns | 1250 ns | no |
| `ws2811-400k` | 500 ns | 1200 ns | 2500 ns | no |
| `sk6812` | 300 ns | 600 ns | 1200 ns | no (RGB only, no RGBW) |

Any value can be overridden per section with a `timing` block, see `config.full-example.yaml`. SPI can only produce multiples of one SPI bit, so the driver rounds: it picks the number of SPI bits per LED bit (`k`, 3 to 8) and the SPI clock that match the wanted timing best, and prints what it really sends at startup. `scripts/test-pattern.py --plan` shows this for all presets.

To check a strip without the UDP interface, stop the service and run `scripts/test-pattern.py` (see `--help`).

### Using the driver from Python

```python
import wsdriver   # interface/wsdriver.py

strip = wsdriver.Strip('/dev/spidev0.0', chip='ws2815')
strip = wsdriver.Strip('/dev/spidev0.0', chip='ws2812b', t1h_ns=850)   # preset with one value changed
strip = wsdriver.Strip('/dev/spidev0.0', t0h_ns=300, t1h_ns=900, period_ns=1250, reset_us=300)

print(strip.actual)               # the timing really sent, plus k and the SPI clock
strip.write(b'\xff\x00\x00' * 10)  # bytes go out exactly as given, in the strip's colour order
strip.close()
```

## Usage

Netcat examples:

```bash
echo -ne '\xff\x00\x00\x00\xff\x00\x00\x00\xff' | nc -u 127.0.0.1 54321
```
```bash
cat /dev/urandom | nc -u 127.0.0.1 54321
```

Python examples:

```python
import socket
sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
sock.sendto(b'\xff\x00\x00\x00\xff\x00\x00\x00\xff', ('127.0.0.1', 54321))
```

## To-Do / Known Issues

- [ ] Fix layout_rotate function (canvas.py, Sections class)
- [ ] Fix the layout_reverse function (canvas.py, Section class)
- [ ] Add a layout_mirror option (canvas.py, Section class)
- [ ] Validation of the yaml configuration, proper error handling and defaults (config.py)
- [ ] Improve text generation (hard breaks) and handling of unknown characters (text.py)
- [ ] Better reset handling instead of trusting the python garbage collector (interface.py)
- [ ] Run the service as an unprivileged user in the `spi` group instead of root (possible now that the driver uses spidev)
- [ ] Support RGBW strips and clocked strips like APA102 (driver/ws_spi.c, canvas.py)