# Recordings

The **Recordings** tab of the **RTL-SDR** page holds everything [Radio](Listen.md) and the [Waterfall](Waterfall.md)
recorded. It needs no stick, so you can go through it later.

To make one, press **Record** on Radio or Waterfall. While something is being recorded, this tab says so at the top and
can stop it.

## Finding one

Each recording shows its frequency, what is known to be there, when it was made, how long it is and its size. The name comes
from the station itself, from your frequency list on the Waterfall tab, or from the band. Search looks at names, notes and
frequencies. Show only sound, only IQ recordings or only the starred ones, and sort by time, length, size or frequency.

## Playing it

- **Sound** is drawn by how loud it is. Tap the picture or drag on it to play from there. **-10 s** and **+10 s** jump, and
  the space bar plays and pauses. **Skip the silence** passes over quiet stretches.
- **Everything (IQ)** is drawn as a waterfall, with time from left to right and the highest frequency on top. **Open in
  Waterfall** plays it there, and you can tune around in it as if it were live.

**Tune to it** opens the Waterfall on the same frequency, live.

## Keeping it in order

Give a recording a name, a note or a star. With a GPS fix, the place where it was made is kept too. **Copy to** saves a copy
somewhere else, **Folder** opens the folder, and **Delete** asks once and then deletes the file for good.

The files are ordinary WAV files in `~/quartermaster/listen`. WAV files you put there yourself, such as those of SDR++, are
listed too. Names, notes and places are in `recordings.json` beside them. Nothing here is uploaded. If the app or the computer
stopped in the middle of a recording, what was saved up to then is still listed.

Recording or sharing what you hear can be restricted even where listening is not. Check the rules where you are.
