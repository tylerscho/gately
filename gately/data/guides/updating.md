# Updating gately

## If you use the gately app

The app checks for a new version once a day, and a message tells you when one is ready. Then open the gately icon in
your menu bar and choose **Install gately** with the new version number. To check now, choose **Check for updates** in
the same menu.

## If you installed with the Install link

Ask your AI: "update gately".

It runs two commands:

- `git -C ~/.local/share/gately/app pull`, which downloads the newest gately.
- `gately setup`, which puts the new version in place.

Without the app, gately does not look for updates by itself. Update whenever you like.

## Either way

Your runs, your taste and your settings stay as they are.
