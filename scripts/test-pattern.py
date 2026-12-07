#!/usr/bin/env python3
# Sends test patterns straight through the ws_spi driver, bypassing the UDP
# interface. Stop the service first: sudo systemctl stop ledsgc
#
#   scripts/test-pattern.py                      # all patterns, WS2815, 48x24
#   scripts/test-pattern.py --pattern chase
#   scripts/test-pattern.py --chip ws2812b --t1h-ns 850
#   scripts/test-pattern.py --plan               # only print timings, no hardware

import argparse
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'interface'))
import wsdriver

PATTERNS = ['pixels', 'bars', 'white', 'chase', 'random']


def parse_args():
    p = argparse.ArgumentParser(description="Test patterns for the ws_spi driver")
    p.add_argument('--device', default='/dev/spidev0.0')
    p.add_argument('--chip', default=None, help="preset: " + ', '.join(wsdriver.presets()) + " (default ws2815 unless all timings are given)")
    p.add_argument('--t0h-ns', type=int)
    p.add_argument('--t1h-ns', type=int)
    p.add_argument('--period-ns', type=int)
    p.add_argument('--reset-us', type=int)
    p.add_argument('--k', type=int, default=0, help="force SPI bits per LED bit")
    p.add_argument('--spi-hz', type=int, default=0, help="force SPI clock")
    p.add_argument('--width', type=int, default=48)
    p.add_argument('--height', type=int, default=24)
    p.add_argument('--order', default='RGB', help="channel order on the wire, e.g. RGB or GRB")
    p.add_argument('--brightness', type=float, default=0.1)
    p.add_argument('--pattern', default='all', choices=['all'] + PATTERNS)
    p.add_argument('--seconds', type=float, default=5, help="how long each pattern stays (random: how long it runs)")
    p.add_argument('--plan', action='store_true', help="print the timing table for all presets and exit")
    return p.parse_args()


def print_plan():
    print("{:<12} {:>3} {:>9}   {:>12} {:>12} {:>14}".format('chip', 'k', 'SPI Hz', 't0h want/get', 't1h want/get', 'period want/get'))
    for chip in wsdriver.presets():
        want = wsdriver.timing(chip)
        got = wsdriver.quantize(chip)
        print("{:<12} {:>3} {:>9}   {:>5} / {:<5} {:>5} / {:<5} {:>6} / {:<5}".format(
            chip, got['k'], got['spi_hz'],
            want['t0h_ns'], got['t0h_ns'], want['t1h_ns'], got['t1h_ns'], want['period_ns'], got['period_ns']))


class Tester:
    def __init__(self, strip, args):
        self.strip = strip
        self.n = args.width * args.height
        self.width = args.width
        self.height = args.height
        self.order = ['RGB'.index(c) for c in args.order.upper()]
        self.brightness = args.brightness
        self.seconds = args.seconds
        self.worst = 0.0

    def color(self, r, g, b):
        rgb = [int(v * self.brightness) for v in (r, g, b)]
        return bytes(rgb[i] for i in self.order)

    def send(self, pixels):
        frame = b''.join(pixels)
        start = time.monotonic()
        self.strip.write(frame)
        took = time.monotonic() - start
        self.worst = max(self.worst, took)
        return took

    def hold(self, pixels, label):
        took = self.send(pixels)
        print("  {:<40} write took {:.1f} ms".format(label, took * 1000))
        time.sleep(self.seconds)

    def pixels(self):
        off = self.color(0, 0, 0)
        for index, label in [(0, 'first'), (self.n // 2, 'middle'), (self.n - 1, 'last')]:
            frame = [off] * self.n
            frame[index] = self.color(255, 255, 255)
            self.hold(frame, "single white pixel, {} (index {})".format(label, index))

    def bars(self):
        colors = [self.color(255, 0, 0), self.color(0, 255, 0), self.color(0, 0, 255)]
        frame = []
        for y in range(self.height):
            frame += [colors[y * 3 // self.height]] * self.width
        self.hold(frame, "rows top to bottom: red, green, blue")

    def white(self):
        self.hold([self.color(255, 255, 255)] * self.n, "all white at brightness {}".format(self.brightness))

    def chase(self):
        print("  one pixel running along the strip")
        off = self.color(0, 0, 0)
        on = self.color(255, 255, 255)
        end = time.monotonic() + self.seconds
        index = 0
        while time.monotonic() < end:
            frame = [off] * self.n
            frame[index % self.n] = on
            self.send(frame)
            index += 1

    def random(self):
        print("  random frames for {:.0f} s, watch for flicker or stuck pixels".format(self.seconds))
        end = time.monotonic() + self.seconds
        frames = 0
        total = 0.0
        while time.monotonic() < end:
            raw = os.urandom(self.n * 3)
            total += self.send([bytes(int(v * self.brightness) for v in raw)])
            frames += 1
        print("  {} frames, average write {:.1f} ms".format(frames, total / frames * 1000))

    def clear(self):
        self.send([self.color(0, 0, 0)] * self.n)


def main():
    args = parse_args()
    if args.plan:
        print_plan()
        return

    overrides = {'t0h_ns': args.t0h_ns, 't1h_ns': args.t1h_ns, 'period_ns': args.period_ns, 'reset_us': args.reset_us}
    chip = args.chip
    if chip is None and not all(overrides.values()):
        chip = 'ws2815'

    try:
        strip = wsdriver.Strip(args.device, chip=chip, k=args.k, spi_hz=args.spi_hz, **overrides)
    except wsdriver.DriverError as e:
        sys.exit("ERROR: {}".format(e))

    a = strip.actual
    n = args.width * args.height
    expected = (n * 3 * a['k'] + 2 * a['reset_us'] * a['spi_hz'] / 8e6) * 8 / a['spi_hz']
    print("Device {}, chip {}, {} pixels".format(args.device, chip or 'custom', n))
    print("Wanted: t0h {t0h_ns} ns, t1h {t1h_ns} ns, period {period_ns} ns, reset {reset_us} us".format(**strip.wanted))
    print("Sent:   t0h {t0h_ns} ns, t1h {t1h_ns} ns, period {period_ns} ns ({k} SPI bits per LED bit at {spi_hz} Hz)".format(**a))
    print("A full frame should take about {:.1f} ms. Much more or less means the SPI clock is off.".format(expected * 1000))

    tester = Tester(strip, args)
    names = PATTERNS if args.pattern == 'all' else [args.pattern]
    try:
        for name in names:
            print(name)
            getattr(tester, name)()
    except KeyboardInterrupt:
        pass
    except wsdriver.DriverError as e:
        sys.exit("ERROR: {}".format(e))
    finally:
        try:
            tester.clear()
        except wsdriver.DriverError:
            pass
        strip.close()
    print("Slowest write: {:.1f} ms".format(tester.worst * 1000))


if __name__ == '__main__':
    main()
