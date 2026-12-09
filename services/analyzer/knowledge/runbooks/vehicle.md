# Vehicle and sensors runbook

## Empty sensor in the manifest
Signals: a `MANIFEST sensor=... files=0 bytes=0` line at the end of the copy log, while the other sensors have files. Copy, upload and pipeline only move what is on the disk, so a sensor that recorded nothing was already empty in the vehicle. Look earlier in the copy log for recorder warnings about that sensor. Owner: Vehicle. The data cannot be recovered.

## Recorder warnings
Signals: lines starting with `recorder:` in the copy log, such as `rear_cam: device not responding` or `radar: no frames on bus`. The copy reads the vehicle recorder's own log, so these are problems that happened during the drive. Owner: Vehicle (camera, radar, cabling, power).

## CAN bus errors
Signals: `recorder: can: bus-off events=...` and `frames dropped`. Signals such as vehicle speed have holes. Owner: Vehicle (bus termination or harness).

## GPS time sync
Signals: `recorder: gps time sync lost` in the copy log, and `timestamp drift sensor=gps` in the pipeline. Owner: Vehicle (GPS antenna or receiver).
