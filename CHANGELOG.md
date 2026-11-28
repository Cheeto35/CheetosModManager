# Changelog

## 1.2.1

- Submitting, editing or removing a mod now updates Mod Manager by itself. After the GitHub form opens, the status bar follows it: "waiting for GitHub", then "the list's bot is checking…", then "✓ Mod is listed." and the list refreshes. That's usually under a minute after you press Submit on GitHub, with no more waiting for a refresh.
- If the bot can't list a mod, Mod Manager shows its reason (for example "The latest release has no .dll or .zip file attached."). Fix it by editing the issue on GitHub, and Mod Manager keeps watching.
- It watches the list's commit feed, which doesn't count against GitHub's 60 checks an hour, and only asks GitHub's API about the issue every 15 seconds.

## 1.2.0

- Safety check: the community list's bot now looks inside every new release for things harmful mods do. It flags code that starts other programs, edits the registry, loads hidden code, tampers with other programs, watches the keyboard, mentions where browsers and Discord keep logins, or contains a Discord webhook. Each mod shows "⚠ N warnings", "✓ Checked" or "Not checked yet". Click it (or ⋯ → Safety check…) for details. Installing or updating a mod with warnings asks first. Nothing is blocked.
- Mod Manager refuses a file that isn't the one the safety check looked at, for example if an author replaced a release file after the check.
- Grid view: the ▦ Grid / ☰ List button switches between a list and a grid of tiles. Your choice is remembered.
- Pictures: mods can have a picture, shown on their card. Add one when you submit or edit a listing: paste a link, or drag a picture onto the GitHub form.
- Tags: pick from default tags (Gameplay, Combat, Crafting, Building, Items, Creatures, Quality of life, Visual, Server tools, Library) or add your own. Click a tag above the list, or on a card, to filter by it. Clicking several shows mods with all of them. You can also type tag:combat in the search box.
- Sort by name, newest or recently updated. Search also matches repo names.
- Every card has a coloured badge in its top-left corner showing who installs the mod: C (players, green), S (server owners, blue) or S+C (both, purple). Hover it for a reminder.
- The Client mods / Server mods / All filter starts on your launcher's kind: the client launcher hides server-only mods, and the server launcher hides client-only mods. A line under the list says how many are hidden.

## 1.1.1

- ⟳ Refresh always gets the newest list. Before, GitHub could hand out a copy up to 5 minutes old, so people saw different lists right after a mod was added. Reopening Mod Manager also refreshes a list that's more than 5 minutes old.
- Remove from the list (in a mod's ⋯ menu): the person who added a mod, or the owner of its GitHub repo, can take it off the community list.
- Edit listing (in a mod's ⋯ menu): change a listed mod's name, description, side or tags. Same people as above.
- The owner of the community list can edit or remove any listing.
- Scrolling fixes: searching or filtering after scrolling down no longer leaves a blank page. The Modpacks and Server pack tabs scroll when they're taller than the window, so their bottom buttons are always reachable. The mouse wheel scrolls whichever list is under the pointer.

## 1.1.0

- Modpacks are built in, with a new Modpacks tab. Keep mods in packs and choose which servers each pack loads on. The right mods are swapped in when the game starts. Based on Modpacks by Shadow.
- Add to pack: put any mod from the list straight into a pack.
- Server pack (server launcher): pick the mods players need, then share your server's address.
- Join a server's pack: enter a server's address, and Mod Manager downloads its mods and loads them only on that server. The first time you join a server that shares a pack, Mod Manager offers to set it up, and it updates on later joins.
- Safer downloads, from Sheikah Mods by Shadow: HTTPS uses a bundled, up-to-date certificate list, so PCs with an old certificate store still connect. Large mods (up to 512 MB) stream straight to disk. Packs download four mods at a time and show "Downloading 3 of 8". Link packs check every redirect.
- Fixed a rare launcher crash when a download started right after closing a window.

## 1.0.0 - first release

- Browse and search the community mod list, with client/server filters.
- One-click install, update, update all and uninstall from GitHub releases.
- Submit a mod from the launcher.
