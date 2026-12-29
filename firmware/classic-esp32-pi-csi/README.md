# Classic ESP32 + Raspberry Pi CSI probe

This experimental ESP-IDF project uses one classic ESP32-D0WD-V3 as the CSI
receiver. A Raspberry Pi Wi-Fi interface sends controlled UDP packets through
its access point; the ESP32 reports the measured CSI amplitude vector over USB
serial to the RuView-fork panel. The Pi AP must use 2.4 GHz because the classic
ESP32 does not support 5 GHz.

The probe packets are ordinary unicast UDP traffic transmitted by the Wi-Fi
driver. The code does not inject raw 802.11 frames and does not turn the ESP32
into a monostatic radar. The ESP32 measures the received Pi-to-ESP path. It does
not infer position, floor, direction, person identity, or distance.

## Build the receiver

Use ESP-IDF 5.4.2 and the target `esp32`:

```sh
idf.py -B build-pi-ap set-target esp32
idf.py -B build-pi-ap menuconfig
```

In **NousFlux CSI probe**, set **Use a Pi Wi-Fi access point as the CSI probe
peer**, the AP SSID, and its WPA2 password. Keep the password in the local
`sdkconfig` file; do not add it to the repository. Select channel 6 to match the
Pi profile below. Then run:

```sh
idf.py -B build-pi-ap build
idf.py -B build-pi-ap -p /dev/ttyUSB1 flash
```

The build itself does not flash. `/dev/ttyUSB1` is the receiver observed in
NF-RV-SW-009. Serial names can swap after USB hub re-enumeration; confirm the
expected receiver MAC with `esptool.py --port /dev/ttyUSB1 chip_id` before
flashing or starting capture. Make a full flash backup before replacing
experimental firmware.

## Pi access point and probe traffic

Use a spare 2.4 GHz Wi-Fi adapter for the AP so the Pi's normal uplink can stay
on its separate interface. The commands below create a WPA2 protected, isolated
network on `wlan1`, channel 6. Replace `CHOOSE_A_PRIVATE_8_PLUS_CHARACTER_KEY`
with the same locally configured key entered in ESP-IDF menuconfig:

```sh
sudo nmcli connection add type wifi ifname wlan1 con-name nf-pi-probe ssid NousFluxProbe
sudo nmcli connection modify nf-pi-probe \
  802-11-wireless.mode ap 802-11-wireless.band bg 802-11-wireless.channel 6 \
  wifi-sec.key-mgmt wpa-psk \
  wifi-sec.psk CHOOSE_A_PRIVATE_8_PLUS_CHARACTER_KEY \
  ipv4.method shared ipv4.addresses 10.42.0.1/24 ipv6.method disabled \
  connection.autoconnect yes
sudo nmcli connection up nf-pi-probe
```

The Pi sender discovers the ESP station from the isolated AP's neighbor table
and sends 64-byte UDP packets at 40 Hz:

```sh
python3 tools/pi_wifi_probe_sender.py --interface wlan1 --rate 40
```

Stop it with `Ctrl-C`. Start the dashboard separately, after confirming it owns
the receiver's USB serial port:

```sh
python3 tools/classic_esp32_dashboard.py \
  --serial /dev/ttyUSB1 --bind 0.0.0.0 --http-port 8766 \
  --record captures/pi-ap-csi.jsonl --record-max-mb 64
```

Open `http://<Pi-address>:8766/#sensing` for the adapter embedded in RuView's
normal Sensing tab. The card reports link availability separately from the
experimental link-change score. Press **Calibrate empty interval** only while
the monitored area is actually still. The compact diagnostic view remains at
`http://<Pi-address>:8766/classic-esp32`. Disconnecting the AP should change
quality to unavailable; reconnecting it should restore CSI without restarting
the dashboard.

## Compatibility with the two-ESP mode

With **Use a Pi Wi-Fi access point** disabled, the same source retains the
existing fixed-channel ESP-NOW sender/receiver build. Build it as two separate
profiles. The Pi mode associates as a station and filters CSI by the BSSID it
actually joined, avoiding an invented phase or source identity.

## Scope of the current physical evidence

On one attached receiver, the Pi AP path produced 48-bin CSI records from the
Pi BSSID at about 39 frames/s over a short smoke capture. This verified packet
delivery and parsing only. The test did not include a controlled empty-room or
walking comparison, and the second ESP sender was still connected during the
smoke capture. A clean one-ESP evaluation requires disconnecting that unused
board and repeating empty, walking, traffic, and loss/recovery trials.

The app, firmware, and current single-link limitations are documented in
[`docs/classic-esp32-colocated-pair.md`](../../docs/classic-esp32-colocated-pair.md).
