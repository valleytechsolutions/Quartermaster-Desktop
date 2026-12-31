# Bookmarks

Keep a Bluetooth or Wi-Fi signal for later, and see every time your own saved logs heard it: the day, the time, for
how long, how strong, and where you were.

![The Bookmarks page with a fictional signal](screenshots/bookmarks.png)

*Fictional signals and places.*

## Bookmark a signal

- **During a wardrive:** click a signal in the live list. A strip under the list says whether you heard it before this
  drive, when it was last heard and how far away that was. Press **☆ Bookmark** to keep it. The drive goes on.
- **Device History:** press **☆ Bookmark** beside the signal's name.
- **Recon, Analyze or an open log:** right-click the row and choose **Bookmark this signal**.
- **By hand:** press **Add signal** on the Bookmarks page and type its address.

A bookmarked signal has a ★ in the live list and in Device History. Press the star again to take the bookmark away.
You are asked first if it has a name of your own or a note.

![A bookmarked signal in the live list of a wardrive](screenshots/wardrive-bookmark.png)

## The Bookmarks page

The list shows each bookmark, how many times it was heard and when it was last heard. Search it by name, note or
address, and sort it by last heard, when you bookmarked it, or name. Choose one to see:

- **Heard now**, with its signal, while a wardrive or Recon hears it.
- How many times it was heard before, in how many logs, and the first and the last time.
- A map of where you were when you heard it, and a timeline.
- One row for each visit: day, time, how long, place, best signal and number of records. Click a row, a point on the
  map or a mark on the timeline to go to that visit.

**Edit** gives it your own name and a note. **Full history** opens it in [Device History](Device-History.md) with every
single record. **Foxhunt** helps you walk to it.

When a bookmarked signal is heard again, a message says so once per drive, on whatever page you are. Untick **Tell me
when it is heard again** in **Edit** to turn that off for one signal.

## Good to know

- A bookmark is one address of one kind (Bluetooth LE, Bluetooth classic or Wi-Fi). Signals with the same name are
  never joined.
- Many phones, watches and earbuds change their Bluetooth address every few minutes. The app says so when an address looks
  like one of those. Such a bookmark may never be heard again, and that does not mean the device was not there.
- The places are where **you** were when you heard it, not where the device was.
- History comes from the logs on this computer, and from logs you [import](Logs-and-uploads.md#import-logs-from-other-devices).
  A drive that is still running is added a few seconds after it ends. **Update history** does it by hand.
- Bookmarks stay on this computer, in `device-history/bookmarks.json` in your Quartermaster folder. They are not
  uploaded. Deleting a log does not delete a bookmark.
