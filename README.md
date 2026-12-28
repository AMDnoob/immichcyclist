# immichcyclist

A dashboard that pulls your rides from Strava and shows them on a map with the matching photos from [Immich](https://immich.app).

- **Stage profiles.** Each ride gets an elevation profile with your photos pinned where you took them. Move along it to follow the ride, or play the photos in order.
- **All your rides on one map**, with search and grouping by year or country.
- **3D prints.** Turn a ride into a relief map or a stage profile plaque, or print a whole country with every ride on it. Set the size you want, or split a big map into hexagon or square tiles over several plates. Downloads are 3MF files with four colors, or one-color STL files.
- **Locations for camera photos.** Photos without GPS get one from your position on the ride at that moment. Photos that already have a location are never changed.

## Set it up

You need Docker, a running Immich (version 3) and a Strava account.

1. Copy `.env.example` to `.env` and set `IMMICH_URL`.
2. Run `python3 connect_strava.py`. It walks you through connecting Strava and writes `users.json`. The Immich API key needs `user.read`, `asset.read` and `asset.update`.
3. Build it and fetch your rides:

   ```
   docker compose build
   docker compose run --rm sync prepare
   docker compose up -d
   ```

4. Open http://localhost:3033 and sign in with your Immich account.

### Single sign-on

The dashboard uses whatever sign-on Immich is set up with, and shows its button on the sign-in page. In your provider's settings, add the dashboard's address followed by `/oauth` as another redirect address, for example `https://rides.example.com/oauth` and `http://localhost:3033/oauth`. Nothing needs to change here. If your provider lets anyone sign in, as Google does, turn off **Auto register** in Immich's OAuth settings, or strangers can create accounts on your Immich.

Strava limits how much an app can download per day, so the full routes of a long history can take a few days. Rides with photos come first.

## Add locations to photos

```
docker compose run --rm sync preview
docker compose run --rm sync apply
```

`preview` changes nothing and writes `state/report.csv`. After `apply`, new photos are checked every 6 hours, and each change is logged in `state/changes.csv`. There's no undo, so look at the preview first.

For rides that aren't on Strava, put `.gpx` files in `state/gpx`. To correct a camera clock or use your phone's photos as a source of locations, see the notes at the top of `sync/main.py`.

## 3D prints

Open a ride, or pick a country, and choose **Make a 3D print**. The 3MF file keeps each color as its own part, set to filament slots 1 to 4: base, land, route, and lettering with photo spots. It opens that way in Orca Slicer, Bambu Studio and Snapmaker Orca. Other slicers may ask you to pick a filament for each part.

**Sizes.** Set the longest side, or an exact width and depth, plus the height of the tallest hill and the plate under it. Empty boxes are worked out for you.

**Tiles.** Hexagon and square tiles let a map be larger than your printer. Each tile has its number underneath, matching the preview. The optional keys are small bow ties: lay them on the table, then lower the tiles onto them so they sit in the pockets underneath.

**Several plates in one file.** Slicers only keep a layout of several plates when the file also holds full printer settings. To get that, save any project from Orca Slicer, Snapmaker Orca or Bambu Studio with your printer and four filaments chosen, and copy it to `state/printer.3mf`. Its printer, filament and print settings are used for every print. Without it, you get a ZIP with one 3MF for each plate, laid out for the bed size you enter.

Making a print of an area downloads its terrain from a public AWS data set, so that service sees roughly which area you asked for.

## Privacy

Your routes can show where you live. Only the Immich user whose API key is in `users.json` can sign in. If you put the dashboard on the internet, use https and a strong Immich password. Never commit `users.json` or `state/`.

## Credits

Map data © [OpenStreetMap](https://www.openstreetmap.org/copyright) contributors. Country outlines from [Natural Earth](https://www.naturalearthdata.com). Terrain from [Terrain Tiles](https://registry.opendata.aws/terrain-tiles/), which combines [many public sources](https://github.com/tilezen/joerd/blob/master/docs/attribution.md). Maps drawn with [Leaflet](https://leafletjs.com), 3D previews with [three.js](https://threejs.org). Not affiliated with Strava or Immich.
