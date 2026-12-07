#!/bin/bash

PROJECT_DIR=$(realpath $(realpath $(dirname "$0"))/..)

echo
echo "STEP 1: Updating your system ..."
sudo apt update
sudo apt -y upgrade
sudo rpi-update

echo
echo "STEP 2: Check if python 3 is installed..."
if ! command -v python3 &> /dev/null
then
    sudo apt -y install python3
    if ! command -v python3 &> /dev/null
    then
        echo "ERROR: Python 3 could not be installed"
        exit
    fi
fi
echo "Python 3 found"

echo
echo "STEP 3: Installing or upgrading python3-pip and python3-venv ..."
sudo apt -y install python3-pip python3-venv

echo
echo "STEP 4: Creating venv and installing requirements ..."

cd "${PROJECT_DIR}"
python -m venv venv
sudo chmod +x venv/bin/pip venv/bin/pip3 venv/bin/python venv/bin/python3
venv/bin/pip install -r requirements.txt

echo
echo "STEP 5: Building the LED driver ..."
sudo apt -y install gcc make
make -C "${PROJECT_DIR}/driver"

echo
echo "STEP 6: SPI settings ..."
BOOT_DIR=/boot/firmware
[ -f "${BOOT_DIR}/config.txt" ] || BOOT_DIR=/boot

if [ -f "${BOOT_DIR}/config.txt" ] && [ -f "${BOOT_DIR}/cmdline.txt" ]; then
    NEED_CONFIG=0
    NEED_CMDLINE=0
    grep -q '^dtparam=spi=on' "${BOOT_DIR}/config.txt" || NEED_CONFIG=1
    grep -q 'spidev.bufsiz=' "${BOOT_DIR}/cmdline.txt" || NEED_CMDLINE=1

    if [ "${NEED_CONFIG}" -eq 0 ] && [ "${NEED_CMDLINE}" -eq 0 ]; then
        echo "SPI is already set up."
    else
        echo "The driver needs SPI enabled, a fixed core clock and a larger SPI buffer."
        echo "This changes ${BOOT_DIR}/config.txt and ${BOOT_DIR}/cmdline.txt (backups are kept as *.ledsgc.bak)."
        read -p "Type 'y' to apply, anything else to skip: " spi_choice
        if [ "$spi_choice" = "y" ]; then
            if [ "${NEED_CONFIG}" -eq 1 ]; then
                sudo cp "${BOOT_DIR}/config.txt" "${BOOT_DIR}/config.txt.ledsgc.bak"
                printf '\n# LEDs-get-crazy: SPI LED driver\n[all]\ndtparam=spi=on\n[pi3]\ncore_freq=250\n[pi4]\ncore_freq=500\ncore_freq_min=500\n[all]\n' | sudo tee -a "${BOOT_DIR}/config.txt" > /dev/null
            fi
            if [ "${NEED_CMDLINE}" -eq 1 ]; then
                sudo cp "${BOOT_DIR}/cmdline.txt" "${BOOT_DIR}/cmdline.txt.ledsgc.bak"
                sudo sed -i '1 s/$/ spidev.bufsiz=65536/' "${BOOT_DIR}/cmdline.txt"
            fi
            echo -e "\033[33mSPI settings written. Reboot before starting the interface.\033[0m"
        else
            echo "SPI settings skipped. See README.md for the manual steps."
        fi
    fi
else
    echo "No Raspberry Pi boot configuration found. Enable SPI for your board manually, see README.md."
fi

echo