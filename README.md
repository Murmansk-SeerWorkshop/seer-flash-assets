# Seer Flash assets

Independent public PNGs for Flash soulmarks. The database supplies the
decimal **icon_id** (not soulmark_id). Read manifest.json, select icons[id],
fetch effectIcon/{id}.png at the same commit and verify its sha256 before
caching. A missing entry does not authorize substituting a Unity image.

The refresh workflow verifies the current SeerAPI release marker and reads
only the icon identities. Every four hours it checks one sixth of the IDs
plus all missing IDs against https://seer.61.com/resource/effectIcon/{id}.swf.
The pinned SeerAPI FFDec renderer converts changed files, and the manifest
and PNGs are published in one commit. A failed image job never gates the
game release. Per-ID failures are recorded in the flash-diagnostics artifact.

The initial migration used verified Flash PNGs from the pre-split database.
A null swf_sha256 means the original SWF digest was not recorded there.
Each successful conversion supplies the digest. PNG sha256 is always required.
Do not use a missing, invalid or retired mapping from an older manifest.
