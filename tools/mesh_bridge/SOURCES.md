# MeshStick bridge source baseline

The optional bridge runs established upstream host implementations. It does not
replace the SX1262 firmware, implement radio cryptography, or translate raw modem
TCP into a companion protocol.

| Component | Reviewed baseline | License / source |
| --- | --- | --- |
| meshtasticd | Official `beta` OCI manifest resolved 2026-12-30: `sha256:23e92b1331a3a471eaef0c63cbca4365ca40b3111a9781cfdbe5a5114e5773d4` | [Meshtastic firmware, GPL-3.0-or-later](https://github.com/meshtastic/firmware) |
| Meshtastic Python API | `meshtastic==2.7.11` | [Official Python client](https://github.com/meshtastic/python) |
| openHop Core | `7a38fb59ef4aea75b8d8532e21550a1e0ecb9a33`, package 1.1.4 | [openHop Core, MIT](https://github.com/openhop-dev/openhop_core/tree/7a38fb59ef4aea75b8d8532e21550a1e0ecb9a33) |
| Python base image | `3.12-slim-trixie` OCI manifest resolved 2026-12-30: `sha256:df5f432ededef71dda688441d1e57f631b2427541ac6cce5cf65da41745d3f76` | [Docker Official Python image](https://hub.docker.com/_/python) |

The base images and main host libraries are pinned. Distribution package and
transitive Python dependencies are resolved at image-build time, so this is not
a fully reproducible dependency lock. Keep the built image IDs with test results.

The MeshStick pin assignments in `meshtastic.yaml` follow the official
[Meshtastic profile](https://github.com/meshtastic/firmware/blob/master/bin/config.d/lora-usb-meshstick-1262.yaml).
The OpenHop host configuration follows its pinned
[CH341 example](https://github.com/openhop-dev/openhop_core/blob/7a38fb59ef4aea75b8d8532e21550a1e0ecb9a33/examples/common.py):
CS0, Reset2, Busy4, IRQ6, RXen1, no separate TXen, DIO2 RF switching,
DIO3 TCXO1.8V. These are CH341 GPIO identifiers. Generic CH341 adapters and
PineDio have different wiring and are rejected by this controller.

The pinned firmware's [Portduino identity handling](https://github.com/meshtastic/firmware/blob/v2.7.26.54e0d8d/src/platform/portduino/PortduinoGlue.cpp)
supports the same explicit `--hwid` for bootstrap and physical operation.
Its [region configuration handler](https://github.com/meshtastic/firmware/blob/v2.7.26.54e0d8d/src/modules/AdminModule.cpp)
enables transmission on the first region selection; new-state bootstrap separately
reasserts and verifies TX=false before opening USB. Later physical starts preserve
the saved Transmit choice and modem settings after validating complete state,
region and identity. Partial, corrupt or mismatched state is refused. Simulation
uses separate state and retains receive-only operation.

OpenHop's established protocol/cryptography dependencies remain upstream
dependencies. Its companion/radio interfaces provide the protocol. A narrow
command allow-list permits channel setup and, only with explicit TX opt-in,
normal text messaging through a bounded sender. Receive-only operation denies
outbound injection; no forwarding or automatic advertisement loop is enabled.

OpenHop license notice for the profile adapted from its examples:

```text
MIT License

Copyright (c) 2025 Lloyd Newton

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```
