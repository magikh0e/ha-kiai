# Cameras and Live View

## Set the areas first

Kiaʻi doesn't guess what a camera can see. It uses Home Assistant's **areas**: a sensor
and a camera in the same area go together.

1. Pick your cameras in Kiaʻi under **Cameras and privacy**.
2. In **Settings → Areas**, give each camera the same area as the sensors it can see.

For example, a driveway camera, the driveway gate and the garage door could all be in
**Driveway**.

## Live view

Once you've picked a camera you get an extra one, `camera.kiai_live_view`. It shows the
camera nearest the last sensor that tripped, whether the alarm is armed or not.

![The live view following the driveway gate](../docs/images/monitor-driveway.png)

- If a sensor trips where there is no camera, the picture stays where it was.
- It moves to the new camera at once, then refreshes about once a second, so it is for watching, not smooth video.
- It says **No picture** when the camera is off, unplugged or not answering. It never
  freezes on an old picture.

## Snapshots

When the alarm goes off, a door starts the entry delay, or movement is spotted, Kiaʻi
takes three pictures from each camera, nearest first. None are taken in test mode.

- They're stored in `/config/kiai_evidence`, not in the public `www` folder.
- Links sent to phones work for 24 hours, or until Home Assistant restarts.
- Removing Kiaʻi leaves them behind, so delete the folder yourself.
- They're deleted after 14 days by default, and they are included in backups.
- If you come home and disarm in time, the pictures of you are deleted.

### Look back at them

The **Monitor** screen of the [example dashboard](Dashboards.md) shows the newest six
occasions. Tap one for all its pictures. Everything that is still saved is under
**Media → Kiaʻi**, with a folder for each time. An entry delay and the alarm that follows
share one.

Pictures from before version 0.7.0 are there too, under **Other pictures**.

Anyone who can log in to your Home Assistant can look at them.

## Privacy

- **Privacy switches** are turned on while the alarm is disarmed or people are home, and
  off when it's armed away.
- **Turn cameras off when people are home** does the same for cameras that support it.

## Cameras you unplug

Add them under **Cameras you sometimes unplug** as well as **Cameras**. Kiaʻi won't report
them as a problem, and uses them again as soon as they're back.
