# Ownership and replies

## Teams and what they own
Vehicle: sensors, recorder, cabling and firmware in the car. Station Support: the copy stations, their disks, cables and clocks, and the vehicle disks. Infrastructure: networks, DNS, the upload gateway, tokens and cloud storage. Data Engineering: the pipeline code, its workers and supported schemas.

## Deciding the owner
The owner is the team of the stage where the cause is, not where the symptom shows. A pipeline that fails on corrupted input points to the upload. A missing sensor in a healthy run points to the vehicle. Rule out a stage only with evidence: it completed, its checksum matches, and it has no errors.

## Writing the reply to the requester
Say what happened in one or two sentences, what is lost or will be fixed, and who owns it. Cite the evidence (stage and line). Do not promise data that was never recorded.
