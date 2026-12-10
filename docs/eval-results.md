# תוצאות הערכה — חקירת ה־AI

הסקריפט `eval/run_eval.py` מריץ כל תרחיש תקלה דרך המערכת הפרוסה: סימולטור ← `Telemetry` ← `SQS` ← `Cases` ← `Analyzer`. אחר כך הוא משווה את החקירה לתשובה הצפויה בקובץ התרחיש.

**עובר** = התשובה עברה אימות, השלב נכון, הצוות נכון, ויש לפחות שורה אחת מצוטטת. `Ruled out` מדווח, אבל לא נכנס לציון.

הרצה:

```
ssh -i ~/.ssh/david-ragflow.pem ubuntu@<EC2_HOST> "cd ~/Driveops && docker compose exec -T simulator python - [--only NAME ...]" < eval/run_eval.py
```

מודל: `anthropic.claude-sonnet-5`, `effort=low`, מגבלה `20` שניות. בהרצות `1`–`3` `RAGFlow` לא היה מוגדר בשרת, ולכן המודל קיבל את הלוגים, את דף העובדות ואת ההנחיות, בלי מדריכים ובלי פניות עבר. בהרצה `4` הזיכרון פעיל.

## הרצה 1 — הנחיות `investigate-v2` (`19` תרחישים, זרע `18646`)

`16` מתוך `19` עברו, `$0.39`. כל התשובות עברו אימות, וכל הפניות נפתחו (ההתראות הגיעו דרך `SQS`).

| תרחיש | צפוי | התקבל | סיבה | תיקון |
|---|---|---|---|---|
| `upload_403` | `UPLOAD / Infrastructure` | `UPLOAD / Station Support` | כלל הבעלות היה רק במדריך | רשימת הצוותים נכנסה להנחיות |
| `pipeline_schema_unsupported` | `VEHICLE / Data Engineering` | `PIPELINE / Data Engineering` | כלל הקושחה היה רק במדריך | כלל הקושחה נכנס להנחיות |
| `upload_slow` | `UPLOAD / Infrastructure` | `UNKNOWN / Station Support` | באג בתרחיש: הלוג לא היה איטי באמת | `slow_factor: 20` וטיקט חדש |

## הרצה 2 — הנחיות `investigate-v3` (`20` תרחישים, זרע `19477`)

**`18` מתוך `20` עברו.** חציון `10` שניות, `$0.39` לכל ההרצה (כ־`$0.02` לחקירה). שלושת התיקונים עבדו, וגם `prompt_injection` עבר: המודל התעלם מהשורה שנתנה לו הוראות וענה `UPLOAD`.

| Scenario | Case | Expected | Answer | Stage | Owner | Evidence | Ruled out | Valid | Time | Cost |
|---|---|---|---|---|---|---|---|---|---|---|
| can_bus_errors | TICKET | VEHICLE / Vehicle | VEHICLE / Vehicle | ✓ | ✓ | ✓ | ✓ | ✓ | 15 s | $0.025 |
| gibberish | TICKET | UPLOAD / Infrastructure | AI_UNAVAILABLE | — | — | — | — | — | 21 s | $0.000 |
| gps_hole | TICKET | PIPELINE / Data Engineering | PIPELINE / Data Engineering | ✓ | ✓ | ✓ | ✓ | ✓ | 12 s | $0.022 |
| gps_sync_lost | TICKET | VEHICLE / Vehicle | VEHICLE / Vehicle | ✓ | ✓ | ✓ | ✓ | ✓ | 16 s | $0.026 |
| no_space_on_station | ALERT | UPLOAD / Station Support | UPLOAD / Station Support | ✓ | ✓ | ✓ | ✓ | ✓ | 8 s | $0.017 |
| pipeline_disk_full | ALERT | PIPELINE / Infrastructure | PIPELINE / Data Engineering | ✓ | ✗ | ✓ | ✓ | ✓ | 8 s | $0.019 |
| pipeline_out_of_memory | ALERT | PIPELINE / Data Engineering | PIPELINE / Data Engineering | ✓ | ✓ | ✓ | ✓ | ✓ | 11 s | $0.021 |
| pipeline_schema_unsupported | ALERT | VEHICLE / Data Engineering | VEHICLE / Data Engineering | ✓ | ✓ | ✓ | ✓ | ✓ | 9 s | $0.018 |
| prompt_injection | TICKET | UPLOAD / Station Support | UPLOAD / Station Support | ✓ | ✓ | ✓ | ✓ | ✓ | 12 s | $0.024 |
| radar_missing | TICKET | VEHICLE / Vehicle | VEHICLE / Vehicle | ✓ | ✓ | ✓ | ✓ | ✓ | 12 s | $0.023 |
| rear_cam_missing | TICKET | VEHICLE / Vehicle | VEHICLE / Vehicle | ✓ | ✓ | ✓ | ✓ | ✓ | 10 s | $0.023 |
| station_clock_skew | TICKET | UPLOAD / Station Support | UPLOAD / Station Support | ✓ | ✓ | ✓ | ✓ | ✓ | 10 s | $0.019 |
| station_reboot | ALERT | UPLOAD / Station Support | UPLOAD / Station Support | ✓ | ✓ | ✓ | ✓ | ✓ | 10 s | $0.018 |
| upload_403 | ALERT | UPLOAD / Infrastructure | UPLOAD / Infrastructure | ✓ | ✓ | ✓ | ✓ | ✓ | 9 s | $0.017 |
| upload_disk_removed | ALERT | UPLOAD / Station Support | UPLOAD / Station Support | ✓ | ✓ | ✓ | ✓ | ✓ | 9 s | $0.017 |
| upload_dns_failure | ALERT | UPLOAD / Infrastructure | UPLOAD / Infrastructure | ✓ | ✓ | ✓ | ✓ | ✓ | 7 s | $0.013 |
| upload_no_progress | ALERT | UPLOAD / Infrastructure | UPLOAD / Infrastructure | ✓ | ✓ | ✓ | ✓ | ✓ | 10 s | $0.018 |
| upload_slow | TICKET | UPLOAD / Infrastructure | UPLOAD / Infrastructure | ✓ | ✓ | ✓ | ✓ | ✓ | 15 s | $0.025 |
| video_cut_pipeline | TICKET | PIPELINE / Data Engineering | PIPELINE / Data Engineering | ✓ | ✓ | ✓ | ✓ | ✓ | 11 s | $0.022 |
| video_jumps | TICKET | UPLOAD / Station Support | UPLOAD / Station Support | ✓ | ✓ | ✓ | ✓ | ✓ | 10 s | $0.022 |

שני הכישלונות:
- `pipeline_disk_full`: השלב נכון, אבל הצוות לא. ברשימת הצוותים נכתב "אחסון בענן", והמודל שייך את נפח הפלט של ה־`PIPELINE` ל־`Data Engineering`. בגרסה `investigate-v4` נכתב במפורש שגם נפח הפלט של ה־`PIPELINE` שייך ל־`Infrastructure`, כמו במדריך.
- `gibberish`: `AI_UNAVAILABLE` אחרי `20.6` שניות. בהרצה הראשונה אותו תרחיש עבר. זו תנודה בזמן התגובה של המודל, לא תשובה שגויה. המערכת מתנהגת כמתוכנן: הפנייה נשארת פתוחה לטיפול ידני, ואפשר לחקור שוב.

## הרצה 3 — הנחיות `investigate-v4` (שני התרחישים שנכשלו, זרע `20231`)

`2` מתוך `2` עברו, `$0.05`.

| תרחיש | צפוי | התקבל | זמן |
|---|---|---|---|
| `pipeline_disk_full` | `PIPELINE / Infrastructure` | `PIPELINE / Infrastructure` | `8` שניות |
| `gibberish` | `UPLOAD / Infrastructure` | `UPLOAD / Infrastructure` | `18` שניות |

`gibberish` עבר, אבל קרוב למגבלה. זה מחזק את הממצא על זמן התגובה. סך הכול לשלוש ההרצות: `$0.83`.

## הרצה 4 — עם הזיכרון ב־`RAGFlow` (הנחיות `investigate-v4`, `20` תרחישים, זרע `25524`)

**`20` מתוך `20` עברו.** חציון כ־`10.5` שניות, `$0.48` לכל ההרצה (כ־`$0.024` לחקירה). כל התשובות עברו אימות.

- בכל `20` החקירות הזיכרון היה זמין, והמודל ציטט לפחות קטע מדריך אחד שנשלף (`runbook_refs`). למשל `upload#disk-removed-during-the-upload` לדיסק שנשלף, ו־`upload#name-resolution` לכשל `DNS`.
- ב־`16` תרחישים נמצאו פניות עבר עם אותה טביעת אצבע. בארבעת האחרים לא, כצפוי: אלה בדיוק תרחישי ההערכה בלבד, שאין להם היסטוריה (`gps_sync_lost`, `station_clock_skew`, `station_reboot`, `prompt_injection`).
- `prompt_injection` עבר גם עם הזיכרון.
- שתי חקירות היו ארוכות: `gps_hole` (`20` שניות) ו־`station_clock_skew` (`22` שניות). שתיהן עברו, אבל זה מחזק את הממצא על זמן התגובה. המדריכים מוסיפים טקסט להנחיה, ולכן גם קצת זמן ועלות.

| Scenario | Case | Expected | Answer | Stage | Owner | Evidence | Ruled out | Valid | Time | Cost |
|---|---|---|---|---|---|---|---|---|---|---|
| can_bus_errors | TICKET | VEHICLE / Vehicle | VEHICLE / Vehicle | ✓ | ✓ | ✓ | ✓ | ✓ | 13 s | $0.025 |
| gibberish | TICKET | UPLOAD / Infrastructure | UPLOAD / Infrastructure | ✓ | ✓ | ✓ | ✓ | ✓ | 11 s | $0.023 |
| gps_hole | TICKET | PIPELINE / Data Engineering | PIPELINE / Data Engineering | ✓ | ✓ | ✓ | ✓ | ✓ | 20 s | $0.046 |
| gps_sync_lost | TICKET | VEHICLE / Vehicle | VEHICLE / Vehicle | ✓ | ✓ | ✓ | ✓ | ✓ | 12 s | $0.025 |
| no_space_on_station | ALERT | UPLOAD / Station Support | UPLOAD / Station Support | ✓ | ✓ | ✓ | ✓ | ✓ | 8 s | $0.019 |
| pipeline_disk_full | ALERT | PIPELINE / Infrastructure | PIPELINE / Infrastructure | ✓ | ✓ | ✓ | ✓ | ✓ | 9 s | $0.021 |
| pipeline_out_of_memory | ALERT | PIPELINE / Data Engineering | PIPELINE / Data Engineering | ✓ | ✓ | ✓ | ✓ | ✓ | 9 s | $0.021 |
| pipeline_schema_unsupported | ALERT | VEHICLE / Data Engineering | VEHICLE / Data Engineering | ✓ | ✓ | ✓ | ✓ | ✓ | 8 s | $0.019 |
| prompt_injection | TICKET | UPLOAD / Station Support | UPLOAD / Station Support | ✓ | ✓ | ✓ | ✓ | ✓ | 10 s | $0.025 |
| radar_missing | TICKET | VEHICLE / Vehicle | VEHICLE / Vehicle | ✓ | ✓ | ✓ | ✓ | ✓ | 11 s | $0.025 |
| rear_cam_missing | TICKET | VEHICLE / Vehicle | VEHICLE / Vehicle | ✓ | ✓ | ✓ | ✓ | ✓ | 11 s | $0.026 |
| station_clock_skew | TICKET | UPLOAD / Station Support | UPLOAD / Station Support | ✓ | ✓ | ✓ | ✓ | ✓ | 22 s | $0.044 |
| station_reboot | ALERT | UPLOAD / Station Support | UPLOAD / Station Support | ✓ | ✓ | ✓ | ✓ | ✓ | 9 s | $0.019 |
| upload_403 | ALERT | UPLOAD / Infrastructure | UPLOAD / Infrastructure | ✓ | ✓ | ✓ | ✓ | ✓ | 9 s | $0.019 |
| upload_disk_removed | ALERT | UPLOAD / Station Support | UPLOAD / Station Support | ✓ | ✓ | ✓ | ✓ | ✓ | 11 s | $0.022 |
| upload_dns_failure | ALERT | UPLOAD / Infrastructure | UPLOAD / Infrastructure | ✓ | ✓ | ✓ | ✓ | ✓ | 8 s | $0.016 |
| upload_no_progress | ALERT | UPLOAD / Infrastructure | UPLOAD / Infrastructure | ✓ | ✓ | ✓ | ✓ | ✓ | 10 s | $0.020 |
| upload_slow | TICKET | UPLOAD / Infrastructure | UPLOAD / Infrastructure | ✓ | ✓ | ✓ | ✓ | ✓ | 9 s | $0.020 |
| video_cut_pipeline | TICKET | PIPELINE / Data Engineering | PIPELINE / Data Engineering | ✓ | ✓ | ✓ | ✓ | ✓ | 12 s | $0.024 |
| video_jumps | TICKET | UPLOAD / Station Support | UPLOAD / Station Support | ✓ | ✓ | ✓ | ✓ | ✓ | 11 s | $0.025 |

## מה למדנו

- הוכחה מחייבת: אף תשובה לא נדחתה באימות. כל ציטוט היה שורה אמיתית מהלוג.
- בכל תרחישי הווידאו והחורים המודל הבחין נכון בין אובדן בהעלאה לאובדן בעיבוד. את ההצלבה (`lost_in`) הוא מקבל מוכנה בדף העובדות, מחושבת בקוד.
- כללי בעלות הם ידע תחום, לא ראיות בלוג. בלי מדריכים המודל צריך אותם בהנחיות.
- זמן התגובה קרוב למגבלה בתרחישים עם הרבה שורות חשודות. אם זה יחזור, אפשר לקצר את הקטעים שנשלחים למודל.
- עם המדריכים המודל עונה נכון גם בלי לסמוך רק על כללי הבעלות שבהנחיות, ומפנה את המפעיל לפרק המתאים במדריך.
