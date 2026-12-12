# ClockworkPi uConsole

The uConsole installer sets up Quartermaster Desktop for a CM4 or CM5 running a 64-bit Debian-based system.
The 1280 × 720 layout shows the main view and controls side by side. The trackball moves the pointer.

## Install or update

Open a terminal on the uConsole as your regular user and run the following command.

```sh
curl -fsSL https://raw.githubusercontent.com/valleytechsolutions/Quartermaster-Desktop/main/uconsole.sh | bash
```

The installer runs the standard setup, records the uConsole as your device and checks whether Linux reports
a battery. It also enables Bluetooth if needed. It leaves boot configuration alone.

Open **Quartermaster Desktop** from the applications menu. Under **Settings → Display**, leave
[Handheld mode](Handheld.md) on **Automatic**. **About** shows the detected device and active mode.
Use **Update** for subsequent releases. The installer keeps your saved mode when you run it again.

To open the app at login, use the following command.

```sh
curl -fsSL https://raw.githubusercontent.com/valleytechsolutions/Quartermaster-Desktop/main/uconsole.sh | QMDESK_AUTOSTART=1 bash
```

## Keyboard controls

| Key | Action |
| --- | --- |
| Alt+N / Alt+P | Next or previous page |
| Alt+1 through Alt+0 | Jump to a page |
| F1 | Show shortcuts |
| F11 | Toggle full screen |
| M | Expand the Wardrive map |
| Ctrl+F | Filter the live list |

## Device settings

- If the device name is missing, rerun the installer or open the app with `QMDESK_DEVICE=uconsole quartermaster-desktop`.
- The battery indicator needs a battery reported by Linux under `/sys/class/power_supply`.
  If it is missing, check the power driver on your uConsole image.
- For expansion board GPS, select **Settings → GPS → Other port** and enter its serial port.
  The app preserves an explicit `/dev/ttyS0` selection on the uConsole.
- A 32-bit user environment requires a 64-bit OS image, even on a 64-bit kernel.

The layout tests include 1280 × 690 for desktops with a panel. Physical uConsole testing is still pending.
