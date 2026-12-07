CC      ?= gcc
CFLAGS  ?= -O2 -Wall -Wextra -std=gnu11

libws_spi.so: ws_spi.c ws_spi.h
	$(CC) $(CFLAGS) -fPIC -shared -o $@ ws_spi.c

clean:
	rm -f libws_spi.so

.PHONY: clean
