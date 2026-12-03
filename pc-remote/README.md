# PC Remote – use your phone as your PC's mouse & keyboard

Control a **Windows PC's** mouse and keyboard from your phone's **browser**, over your home Wi-Fi.
There's no app to install on the phone.

```
 Phone browser  ──Wi-Fi──►  server.py on your PC  ──►  real mouse / keyboard input
```

## Setup (one time)

1. Install **Python 3.9+** from <https://www.python.org/downloads/>.
   During setup, tick **"Add python.exe to PATH"**.
2. Copy this `pc-remote` folder to your PC.
3. Double-click **`start.bat`**. The first run installs what it needs, which takes about a minute.
4. If Windows Firewall asks, click **Allow** for **Private networks**.

## Connect your phone

When the server starts, a browser page opens on your PC with a **QR code** and a **6-digit PIN**.

- Scan the QR code with your phone camera. It connects automatically.
- Or open the address shown, for example `http://192.168.1.5:8765`, in your phone's browser and enter the PIN.

The phone remembers the PIN. Tip: in the browser menu, choose **Add to Home screen** so it opens like an app.

## How to use

### Touchpad

| Gesture | Action |
|---|---|
| Move one finger | Move the cursor (faster swipes move it further) |
| Tap | Left click |
| Double tap | Double click |
| Double tap, then hold and move | Drag, for example to select text or move windows |
| Tap with two fingers | Right click |
| Move two fingers | Scroll up, down, left or right |
| **Left** / **Right** buttons | Hold one with your thumb and move with another finger to drag |

### Volume

The **🔇 / 🔉 − / 🔊 +** buttons under the touchpad control the PC's volume. Each tap changes it by 2%. Hold − or + to keep changing it.

### Keyboard (⌨ button)

- Type in the box using your phone keyboard. Text appears on the PC as you type, including Tamil and emoji.
- **Voice typing:** tap the box, then tap the **🎤 on your phone keyboard** (in Gboard it's at the top right) and speak. The words are typed on the PC.
- The **⌫** and **⏎** buttons work as Backspace and Enter.
- **Ctrl / Alt / Shift / Win:** tap one, then type a letter. For example, tap Ctrl and then type `c` to copy.
- Extra keys: Esc, Tab, the arrow keys, Del, Home, End, PgUp, PgDn, PrtSc and F1–F12.
- Shortcut buttons: Copy, Paste, Cut, Undo, Select all, Alt+Tab, Desktop, Close (Alt+F4) and Start.

### Settings (⚙ button)

Pointer speed, scroll speed and reverse scroll direction.

## Security

- Only devices that know the **PIN** can control the PC. After 5 wrong PINs, that device is blocked for 1 minute.
- The PIN stays the same between runs. It is saved in `%USERPROFILE%\.pc-remote.json`. To get a new one, run `start.bat --new-pin`.
- Run it only on a trusted network such as your home Wi-Fi, not on public Wi-Fi.
- Close the window, or press Ctrl+C, to stop.

## Troubleshooting

| Problem | Fix |
|---|---|
| Chrome shows `ERR_LOCAL_NETWORK_PERMISSION_MISSING` | Tap **Continue** → **Allow** in the "Connect to nearby devices?" prompt. If you denied it earlier: Android **Settings → Apps → Chrome → Permissions → Nearby devices → Allow**, then reload. |
| Phone can't open the page | Make sure both devices are on the same Wi-Fi. Allow Python in Windows Defender Firewall → *Allow an app* → tick **Private**. Some routers have "AP/client isolation" turned on; turn it off, or use a different network. |
| The address shows the wrong IP | Run `ipconfig` and use the Wi-Fi adapter's IPv4 address with `:8765`. |
| Nothing happens in some admin windows | Windows blocks input into apps running as Administrator. Run `start.bat` as Administrator too. |
| Ctrl+Alt+Del doesn't work | Windows doesn't allow programs to send it. This is by design. |
| Port 8765 is already in use | Run `start.bat --port 9000`. |

## For developers

```
pc-remote/
  server.py          Python server: serves the page, WebSocket, PIN check, mouse/keyboard (pynput)
  static/index.html  Phone UI
  static/app.js      Touch gestures, keyboard handling, reconnects
  static/style.css
  static/connect.html  QR page shown on the PC (only reachable from the PC itself)
  tests/             python -m unittest discover -s tests
```

To run it without `start.bat`: `pip install -r requirements.txt` and then `python server.py`.
It also works on macOS and Linux (X11) through pynput, but it has only been designed for Windows.
