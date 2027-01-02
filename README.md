# immichcyclist

A dashboard that pulls your rides from Strava and shows them on a map with the matching photos from [Immich](https://immich.app), Apple Photos on a Mac, or both.

- **Ride along.** Fly over the real landscape along your route, in 3D, stopping at your photos and clips on the way. Place names, a small map and a compass show where you are. Visitors to your public pages can do it too, one day after another.
- **Your words.** Write a story for each ride, and captions for photos.
- **Stage profiles.** Each ride gets an elevation profile with your photos pinned where you took them. Move along it to follow the ride, or play the photos in order.
- **Ride statistics.** Speed, power, heart rate, cadence and temperature, whatever your ride has on Strava. Each gets its own chart under the profile, colors the route on the map, and shows its averages and highs. With a power meter you also get your best 5 seconds to 1 hour. You can show them on public pages too, worked out from your own ride files.
- **All your rides on one map**, with search and grouping by year or country.
- **3D prints.** Turn a ride into a relief map or a stage profile plaque, or print a whole country with every ride on it. Set the size you want, or split a big map into hexagon or square tiles over several plates. Terrain comes in four colors, with the route, lakes, pass flags, small picture frames and a title plaque to glue in. Downloads are 3MF files with the colors set, or one-color STL files.
- **New rides by themselves.** Strava is checked every 15 minutes, and you can choose **Check now**. If Strava needs you to connect again, the dashboard says so.
- **Invite other riders.** Up to 9 friends with an account on your Immich can connect their own Strava. Everyone sees only their own rides and photos.
- **Friends in photos.** Rides are tagged with the people Immich recognizes in their photos. Add or remove friends yourself, and filter rides by who was there.
- **Public country pages.** Share a country's rides with a link. Other riders can download routes as GPX, take just a part, or plan a new route on the roads you've ridden.
- **Locations for camera photos.** Photos without GPS get one from your position on the ride at that moment. Photos that already have a location are never changed.

## Set it up

You need [Docker](https://docs.docker.com/get-docker/), Python 3, and a Strava account with a paid subscription, which Strava asks of anyone who makes an app. Your photos can be in Immich (version 3), in Apple Photos on a Mac, or in both.

Download this repo (**Code**, then **Download ZIP**, or `git clone`), open a terminal in its folder, and run:

```
python3 setup.py
```

It asks where your photos are, walks you through connecting Strava, and opens the dashboard at http://localhost:3033. Run it again to change an answer. If Strava ever stops accepting the connection, run `python3 setup.py strava`.

<details>
<summary>Set it up by hand instead</summary>

1. Copy `.env.example` to `.env` and fill it in. For Apple Photos, see [below](#apple-photos).
2. Copy `users.example.json` to `users.json` and fill it in. The Immich API key needs `user.read`, `asset.read` and `asset.update`. The Strava refresh token needs the scope `activity:read_all`.
3. Run `docker compose build`, `docker compose run --rm sync prepare` and `docker compose up -d`.

</details>

### Single sign-on

The dashboard uses whatever sign-on Immich is set up with, and shows its button on the sign-in page. In your provider's settings, add the dashboard's address followed by `/oauth` as another redirect address, for example `https://rides.example.com/oauth` and `http://localhost:3033/oauth`. Nothing needs to change here. If your provider lets anyone sign in, as Google does, turn off **Auto register** in Immich's OAuth settings, or strangers can create accounts on your Immich.

Strava limits how much an app can download per day, so the full routes and statistics of a long history can take a few days. Rides with photos come first.

## Apple Photos

The dashboard can read the library that the Photos app keeps on a Mac. It opens it read-only and never changes it. Photos and videos show up on your rides, and work in Ride along, public pages and 3D prints like the ones from Immich.

1. In `.env`, set `APPLE_PHOTOS` to your library, for example `"/Users/you/Pictures/Photos Library.photoslibrary"`. If you don't use Immich, also leave `IMMICH_URL` empty and set `DASHBOARD_PASSWORD`.
2. Run `docker compose up -d --build`. The first read takes about a minute, and new photos are added within half an hour or so.

If the library can't be read, macOS may be blocking Docker. Open **System Settings**, **Privacy & Security**, **Full Disk Access**, turn on Docker, and restart it.

- **Copy what's missing to Immich.** Open **Settings** in the dashboard to copy the photos and videos that are only in Apple Photos. Dates, places, favorites, live photos, raw files and edits come along, nothing is deleted, and it continues where it stopped.
- **Both at once.** A photo that's in Immich and Apple Photos is shown once, from Immich. They're matched by name, size, camera and time.
- **iCloud.** If your Mac keeps only small copies, you'll see those. Videos that are only in iCloud can't play. To fix both, choose **Download Originals to this Mac** in the Photos settings.
- **Left out:** hidden photos, screenshots, shared albums, and things sent to you that you haven't saved.
- **After a macOS update** the library's layout can change. The dashboard then keeps showing the last good list and tells you. A newer version of [osxphotos](https://github.com/RhetTbull/osxphotos), which it uses for reading, usually fixes that: change its number in `dashboard/Dockerfile` and build again.
- **Cameras without GPS** are placed by the time of the photo. Apple Photos takes that time as your Mac's own, so photos from abroad can be hours off. The dashboard corrects them where it can tell: from the same camera's photos in Immich, or from the time zone your phone was in, if that puts more of them on rides. If a camera's clock was simply wrong, add it to the `clocks` in `state/settings.json`, as described at the top of `sync/main.py`.

## Add locations to photos

This part is only for Immich.

```
docker compose run --rm sync preview
docker compose run --rm sync apply
```

`preview` changes nothing and writes `state/report.csv`. After `apply`, new photos are checked every 6 hours and after each new ride, and each change is logged in `state/changes.csv`. There's no undo, so look at the preview first.

For rides that aren't on Strava, put `.gpx` files in `state/gpx`. To correct a camera clock or use your phone's photos as a source of locations, see the notes at the top of `sync/main.py`.

## 3D prints

Open a ride, or pick a country, and choose **Make a 3D print**. The 3MF file keeps each color as its own part, set to filament slots 1 to 4: base, land, route, and lettering with photo spots. It opens that way in Orca Slicer, Bambu Studio and Snapmaker Orca. Other slicers may ask you to pick a filament for each part.

**Terrain in four colors.** By default the land is printed in four colors by height, and the route and title are separate pieces to glue in. The download is a ZIP with a 3MF for each set of filaments: terrain, route and title, and lakes or days if the print has them. Each color change in the terrain is level, so a print swaps filament only a few times and needs no prime tower. The route drops into a flat-bottomed slot, and the title plaque sits in a shallow pocket. You can also print the route and title in one go, on one-color terrain, without the extras below.

**Fit.** Glued-in pieces have 0.2 mm of space on each side. Printers differ, so download the fit test first: push its strip into the five slots, and enter the space of the one that fits snugly. It also has a tile key and three magnet holes to try.

**Route pieces.** Print the route in one color, in a color for each day of a trip (up to 40 days, four colors taking turns), or with the steep climbs in their own color. Climbs need rides with altitude.

**Lakes, rivers and flags.** Lakes are flat pieces that sit level with the shore, and rivers are grooves. Small flags stand in holes beside the route, with the name and height of each pass you rode over. Maps wider than 600 km show only the world's larger lakes and rivers, and no passes.

**How the land looks.** There are four ways:

- **Forests, fields and towns** colors open land, forest, and towns with bare rock, like the maps people make with [TrailPrint3D](https://www.trailprint3d.com). It can show the highest land as bare peaks too. Colors change on nearly every layer, so this suits printers with several toolheads best.
- **Bands of color by height** changes color only a few times in the whole print.
- **Contour lines** puts thin lines at round heights on land of one color.
- **Flat steps** makes the land look like stacked cardboard.

Pick a color theme, or change any single filament. Your changes are kept for each theme. Forests and fields come from [ESA WorldCover](https://worldcover2021.esa.int) 2021 (CC BY 4.0: © ESA WorldCover project / Contains modified Copernicus Sentinel data (2021) processed by ESA WorldCover consortium). The dashboard downloads only the pieces it needs from ESA's public files on AWS, and keeps them in the `terrain` volume. If you sell or share prints, credit ESA WorldCover. To use a copy of your own, set `LANDCOVER_URL`, with `{name}` where the tile's name goes.

**How big it is.** The preview shows the size along two sides, and something familiar beside the map: a phone, a sheet of paper, a dinner plate or a road bike wheel.

**Matching scales.** Printing a whole country puts all its rides on one map, at one scale. Single rides are normally each made to fit the size you ask for, so their scales differ. Choose **By scale, so different rides match** under Size and use the same numbers for each, and they'll match each other, and a country map made with those numbers.

**The whole country.** With **Leave no part out, and keep some water around it** ticked, the map takes in the small islands near the coast, keeps at least the strip of water you ask for (8 mm to start with), and keeps every tile that has land or that strip on it. If square tiles would then lack only a corner or two, those are filled in with water. Territories far from the coast stay out, and so do islands too small to print. Untick it to save filament: tiles with hardly any land are then left out.

**Picture frames.** Up to 12 small frames stand on the map where the photos were taken. Pick the photos yourself, or keep the suggested ones. They come in two kinds:

- *Printed in four tones:* the photo itself, in four filaments. You'll see shapes and shadows rather than fine detail, so photos with one clear subject work best.
- *Frames for paper photos:* empty frames, plus a PDF with your photos at the right size to print, cut out and glue in. Print it at 100%. The number in each frame matches the PDF.

For a map on a wall, choose **Hang on a wall: pictures face out**. Each picture then lies level above the land on a short leg, right side up with north at the top. Glue the leg into its hole, then the picture with the same number onto the leg. Both print flat, without supports. It's chosen for you when you add screw slots or magnet holes. Flags on passes still stand up from the map, so you may want to turn those off.

**QR code tag.** A small tag that opens a web address. It fills in the country's public page if you've shared one. Print it light with dark squares, or phones may not read it.

**Mounting.** Holes underneath for magnets of the size you enter, or slots that slide down onto screws with heads up to 8.5 mm wide and shafts up to 4 mm. Both make the plate thicker where they need to.

Ridges and valleys are sharpened a little so they show at print size. To change how much, edit `CRISP` in `dashboard/prints.py`.

**Sizes.** Set the longest side, or an exact width and depth, plus the height of the tallest hill and the plate under it. Empty boxes are worked out for you.

**Tiles.** Hexagon and square tiles let a map be larger than your printer. Each tile has its number underneath, matching the preview. The optional keys are small bow ties: lay them on the table, then lower the tiles onto them so they sit in the pockets underneath.

**Several plates in one file.** Slicers only keep a layout of several plates when the file also holds full printer settings. To get that, save any project from Orca Slicer, Snapmaker Orca or Bambu Studio with your printer and four filaments chosen, and copy it to `state/printer.3mf`. Its printer, filament and print settings are used for every print. Without it, you get a ZIP with one 3MF for each plate, laid out for the bed size you enter.

Making a print downloads its terrain from [Mapterhorn](https://mapterhorn.com), or from a public AWS data set when Mapterhorn doesn't answer. Lakes, rivers and passes come from the public [Overpass](https://wiki.openstreetmap.org/wiki/Overpass_API) service. Those services see roughly which area you asked for. Answers are kept in the `terrain` volume, so the same area is only asked for once. To use other servers, set `TERRAIN_URL` (512 pixel terrarium tiles), `TERRAIN_BACKUP_URL` (256 pixels) or `OVERPASS_URL` in the dashboard's environment.

## Share a country

Strava's API rules only let an app show your data to you. So public pages are made from files you download from Strava yourself, never from the API.

In the dashboard, pick a country and choose **Share this country**. The window lists your rides there with a download link for each. Download the ones you want, drop the files into the window, then choose rides, open the preview and publish. Files from your bike computer or another app work too, if they have times in them.

You can also put ride files in `shares/inbox`. The dashboard adds the ones that match your rides and moves the rest to `not matched`.

To add every ride at once instead:

1. On the Strava website, open **Settings**, then **My Account**. Under "Download your account", choose **Get Started**, then **Request download**. That page can also delete your account, so take care.
2. When the ZIP arrives, put its `activities.csv` and `activities` folder in `state/export`.

Nothing is public until you publish. What a page leaves out:

- The area around each ride's start and finish, at least 500 meters unless you change it.
- At least 1 kilometer around any place where your rides start or finish five times or more, on every ride. The hidden circles are off-center, so they don't point at your door.
- The dates and times of your rides, and Strava links.
- Photos and video clips, unless you choose them. They're saved as new files without the date, place or camera details of the originals, and any taken in the hidden areas are left out. The map does show where along the route each one was taken.
- Rides that aren't public on Strava, unless you tick them yourself.

Visitors can also make 3D prints of the rides, unless you untick it. Those prints use only what's on the page, never your printer's settings or the hidden parts. Your computer makes them one at a time, with a limit for each visitor.

Clips are cut to one minute and made smaller, up to 150 on a page. Untick **Keep the sound in clips** if people say things that shouldn't be public. The page also shows heights, and the temperature if your ride files have it.

**Statistics.** Speed and riding time, power, heart rate and cadence are on the page if your ride files have them. Untick any you'd rather keep to yourself. They're worked out from the files you downloaded, never from Strava's API, and only for the parts of a ride that aren't hidden. They can differ a little from Strava's numbers.

**Comments.** Visitors can write about the whole page, a ride or a photo. Nobody sees a comment until you approve it: your dashboard tells you when there are new ones, and there you can approve, answer or delete them. Visitors only give a name, and their address isn't stored. Each can send six comments an hour, and a page stops taking them when too many are waiting. Untick **Let visitors write comments** to leave them out. They're kept in `shares/comments.json`, and stay when you update the page or share the country again.

Check the preview anyway. A place you started from fewer than five times is only hidden on the rides that started or finished there. Set `DASHBOARD_PUBLIC_URL` in `.env` to your dashboard's web address, so the links you copy work for other people.

**Stop sharing** removes the page and its link, but can't recall files people already downloaded.

The route planner joins rides wherever they come within about 18 meters, so it can mistake a bridge for a junction. It only knows roads you've ridden, not closures or one-way rules.

## Ride along, stories and captions

**Ride along** is on every ride page, and on public pages. Everything with a caption gets a stop, then clips and photos spread along the way, up to about 22. Click the profile to jump, or use the arrow keys and the space bar.

It opens with the whole ride seen from above. After that, a small map with north at the top follows you, and a compass turns with the view. Press the small map to come closer or to see the whole ride again. You can look from behind the rider, from higher up, or straight down. Names of towns, passes and mountains come from OpenStreetMap, through the same Overpass service as the lakes on 3D prints, so it sees roughly which area you ask for. Without an answer, there are just no names.

Choose **Write about this day** on a ride to add its story, and **Add a caption** under a photo. Only you see them until you share the ride: then its story, and the captions of the photos you picked, are on the public page the next time you publish it. They're kept in `shares/stories.json`.

The landscape comes from [Mapterhorn](https://mapterhorn.com) (heights) and [EOxCloudless](https://cloudless.eox.at) (satellite pictures). The browser loads both directly, so those services see roughly which area is being viewed. The satellite pictures are free for non-commercial use only. If you make money with your pages, you need a license from EOX or another source in `dashboard/along.js`.

## Other riders

Friends can use your dashboard with their own Strava.

1. Give each friend an account on your Immich (**Administration**, **Users**). Their photos go there.
2. In your [Strava API settings](https://www.strava.com/settings/api), set **Authorization Callback Domain** to your dashboard's address, without `https://`, and raise the athlete limit to 10. Strava reviews apps that need more than that.
3. In the dashboard, open **Settings**, choose **Invite**, and send them the link. They sign in with their Immich account and choose **Connect with Strava**.

Everyone gets their own folder, in `state/riders` and `shares/riders`, and their own process, which only answers them. Strava allows its data to be shown only to the person it belongs to, so you can't see your friends' rides in the dashboard, and they can't see yours. The files are on your computer, though, so your friends have to trust you with them. Only the owner can make public pages.

When someone disconnects, or you remove them, their rides, stories and tags are deleted, and Strava is told. If they end the connection at Strava, their rides are deleted after two days. Your riders share your app's download limit, so a long history can take a few days.

## Friends in photos

Name people in Immich, and any ride with a photo of them is tagged by itself. Open a ride and choose **Edit friends** to add someone, remove someone, or say which name is you. A photo only counts if it was taken during the ride.

Tags stay in `shares/friends.json`. They aren't sent to Strava, and public pages never include them.

## Privacy

Your routes can show where you live. Only the Immich user whose API key is in `users.json` and the friends you invite can sign in, or whoever knows `DASHBOARD_PASSWORD` if you don't use Immich. If you put the dashboard on the internet, use https and a strong password. Never commit `users.json`, `state/` or `shares/`.

## Credits

Map data © [OpenStreetMap](https://www.openstreetmap.org/copyright) contributors. Country outlines, and lakes and rivers on large maps, from [Natural Earth](https://www.naturalearthdata.com). Terrain [© Mapterhorn](https://mapterhorn.com/attribution), or from [Terrain Tiles](https://registry.opendata.aws/terrain-tiles/), which combines [many public sources](https://github.com/tilezen/joerd/blob/master/docs/attribution.md). Satellite pictures: [EOxCloudless](https://cloudless.eox.at) by [EOX IT Services GmbH](https://eox.at) (contains modified Copernicus Sentinel data 2024), [CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/). Maps drawn with [Leaflet](https://leafletjs.com), Ride along with [MapLibre](https://maplibre.org), 3D previews with [three.js](https://threejs.org). Clips made with [FFmpeg](https://ffmpeg.org). Apple Photos libraries read with [osxphotos](https://github.com/RhetTbull/osxphotos). Not affiliated with Strava, Immich or Apple.
