# Ownership and replies

## Teams and what they own
Vehicle: sensors, recorder, cabling and firmware in the car. Station Support: the upload stations, their disks, power, cables and clocks, and the vehicle disks. Infrastructure: networks, DNS, the upload gateway, tokens and cloud storage. Data Engineering: the pipeline code, its workers, decoders and supported schemas.

## Comparing the two logs
Tickets from data teams describe what they see in the processed data: a video cut, a sensor missing, a hole in a signal. Find the session and time in both logs: they have one line per second with the same key (`session=N t=HH:MM:SS`). Missing in the upload with `not_on_disk`: the vehicle. Missing in the upload with another reason: the station or the disk. Present in the upload but `empty` in the pipeline with a reason other than `input_missing`: the pipeline.

## Deciding the owner
The owner is the team of the stage where the cause is, not where the symptom shows. A pipeline that fails on corrupted input points to the upload. A missing sensor in a healthy run points to the vehicle. Rule out a stage only with evidence: it completed, its checksum matches, and it has no errors.

## Writing the reply to the requester
Say what happened in one or two sentences, what is lost or will be fixed, and who owns it. Cite the evidence (stage and line). Do not promise data that was never recorded.
