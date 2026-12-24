# פריסה ל־AWS (שלב 6)

המערכת רצה על שרת `EC2` אחד (`david-ragflow`, אזור `us-east-1`), יחד עם `RAGFlow` שכבר מותקן עליו.
את ההכנה עושים פעם אחת, ביד. אחריה כל מיזוג ל־`main` שעבר `CI` נפרס לבד (`.github/workflows/cd.yml`).

כל הצעדים ב־`AWS` הם בקונסול, באזור `us-east-1` (N. Virginia).

## 1. כתובת קבועה לשרת

בלי כתובת קבועה השרת מקבל כתובת חדשה בכל הפעלה, והסוד `EC2_HOST` מפסיק לעבוד.

1. `EC2` → `Instances` → `david-ragflow` → `Instance state` → `Start`.
2. `EC2` → `Elastic IPs` → `Allocate Elastic IP address` → `Allocate`.
3. על הכתובת החדשה: `Actions` → `Associate Elastic IP address` → בוחרים את `david-ragflow` → `Associate`.

רושמים את הכתובת. זה `EC2_HOST`.

## 2. תור התראות `SQS` ותור שגיאות (`DLQ`)

1. `SQS` → `Create queue` → `Standard`, שם: `drivetrace-alerts-dlq` → `Create`.
2. `Create queue` → `Standard`, שם: `drivetrace-alerts`.
   בחלק `Dead-letter queue`: `Enabled`, בוחרים `drivetrace-alerts-dlq`, `Maximum receives` = `5` → `Create`.
3. מעתיקים את ה־`URL` של `drivetrace-alerts`. זה `SQS_QUEUE_URL`.

הודעה שנכשלה `5` פעמים עוברת ל־`DLQ` ולא חוזרת לנצח (אפיון §5).

## 3. הרשאות לשרת (`IAM Role`)

1. `IAM` → `Policies` → `Create policy` → `JSON`. מדביקים את `deploy/iam-policy.json`
   ומחליפים את `ACCOUNT_ID` במספר החשבון (מופיע בפינה הימנית העליונה של הקונסול).
   שם: `drivetrace-ec2`.
2. `IAM` → `Roles` → `Create role` → `AWS service` → `EC2` → מסמנים את `drivetrace-ec2` → שם: `drivetrace-ec2`.
3. `EC2` → `david-ragflow` → `Actions` → `Security` → `Modify IAM role` → `drivetrace-ec2` → `Update`.

מה המדיניות נותנת, ורק את זה:
- `sqs:SendMessage` (`Telemetry` מפרסם התראות), `sqs:ReceiveMessage` ו־`sqs:DeleteMessage` (`Cases` קורא ומוחק), רק בתור `drivetrace-alerts`.
- `bedrock-mantle:CreateInference`: קריאה ל־`Claude` דרך `Bedrock`. התיעוד לא נותן פורמט `ARN` למודל, ולכן `Resource` הוא `*`.

כך אין מפתחות `AWS` בקובץ `.env`: השירותים מקבלים הרשאות זמניות מהתפקיד.

## 4. גישה למודל ב־`Bedrock`

`Bedrock` → `Model access`: לוודא ש־`Claude Sonnet 5` (המודל של החקירה) מאושר ב־`us-east-1`. `Sonnet 5.5` ו־`Haiku 5.5` מופיעים בקטלוג, אבל הממשק שלנו (`bedrock-mantle`) מחזיר עליהם `404` (`does not exist`), נכון ל־`10.12.2026`.

בפעם הראשונה שמודל נקרא בחשבון, `AWS` יוצר מינוי ב־`Marketplace` (`aws-marketplace:Subscribe`).
לתפקיד של השרת אין את ההרשאה הזאת, ובכוונה. בלי מינוי, השרת מקבל `403` עם `Your subscription to the model could not be established`.
הפתרון: קריאה אחת למודל עם המשתמש שלך (לא עם השרת), ואז לחכות כמה דקות. בחשבון הזה זה כבר נעשה (`09.12.2026`).

## 5. פורט `8000` לממשק

`EC2` → `david-ragflow` → `Security` → ה־`Security group` → `Edit inbound rules` → `Add rule`:
`Custom TCP`, פורט `8000`, מקור `0.0.0.0/0` → `Save`.

רק `Cases` פתוח לעולם. שאר השירותים פנימיים, וההתחברות לממשק דורשת משתמש וסיסמה.
פורט `22` כבר פתוח, ו־`GitHub Actions` צריך אותו כדי לפרוס.

## 6. הכנת השרת (פעם אחת)

```bash
ssh -i ~/.ssh/david-ragflow.pem ubuntu@<EC2_HOST>
```

על השרת:

```bash
# RAGFlow רץ? (6 קונטיינרים, ביניהם ragflow-server)
docker ps --format '{{.Names}}'

git clone https://github.com/davidavni1221/StageTrace.git ~/Driveops
cd ~/Driveops
cp .env.example .env
nano .env
```

ממלאים ב־`.env`:

| משתנה | ערך |
|---|---|
| `STATION_TOKEN` | ערך אקראי ארוך: `python3 -c "import secrets; print(secrets.token_hex(32))"` |
| `SESSION_SECRET` | ערך אקראי ארוך נוסף |
| `DEMO_USERS` | למשל `dana:<סיסמה>,reviewer:<סיסמה>`. בדיקת העשן מתחברת עם המשתמש הראשון |
| `SQS_QUEUE_URL` | מצעד `2` |
| `AWS_REGION` | `us-east-1` |
| `RAGFLOW_API_KEY` | מהממשק של `RAGFlow` (`API`) |
| `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY` | מהפרויקט ב־`Langfuse` |

הממשק של `RAGFlow` לא פתוח לעולם. כדי להגיע אליו מהמחשב שלך, דרך מנהרת `SSH`:

```bash
ssh -i ~/.ssh/david-ragflow.pem -L 8080:localhost:80 ubuntu@<EC2_HOST>
# ואז בדפדפן: http://localhost:8080
```

שם, פעם אחת:

1. בהגדרות המשתמש ← `Model providers` ← `Set default models`: בודקים שיש מודל ב־`Embedding` (`Bedrock Titan`).
2. יוצרים שתי ספריות ידע (`Dataset`), בדיוק בשמות האלה: `drivetrace-runbooks` ו־`drivetrace-incidents`. מודל ההטמעה `Bedrock Titan`, שיטת החלוקה `General`. הקוד לא יוצר אותן בעצמו: בלעדיהן הטעינה מחזירה `503 KNOWLEDGE_NOT_CONFIGURED`.
3. בהגדרות המשתמש ← `API`: יוצרים מפתח, ומכניסים אותו ל־`RAGFLOW_API_KEY` ב־`.env`.
4. אחרי שינוי ב־`.env`, מפעילים מחדש את השירות וטוענים את הזיכרון (בפריסה הבאה זה קורה לבד):

```bash
cd ~/Driveops && docker compose up -d --force-recreate analyzer
docker compose exec -T analyzer python -c "import urllib.request as u; print(u.urlopen(u.Request('http://localhost:8000/knowledge/seed', method='POST'), timeout=120).read().decode())"
```

המנהרה עובדת רק כל עוד החלון שלה פתוח. אם הדפדפן לא מתחבר ל־`localhost:8080`, פותחים אותה שוב.

## 7. סודות ב־`GitHub`

`GitHub` → המאגר → `Settings` → `Secrets and variables` → `Actions` → `New repository secret`:

| סוד | ערך |
|---|---|
| `EC2_HOST` | הכתובת הקבועה מצעד `1` |
| `EC2_USER` | `ubuntu` |
| `EC2_SSH_KEY` | כל התוכן של `~/.ssh/david-ragflow.pem`, כולל שורות `BEGIN` ו־`END` |

## 8. פריסה ראשונה ובדיקה

`GitHub` → `Actions` → `CD` → `Run workflow`.

מה ה־`CD` עושה (`deploy/deploy.sh`, על השרת):
1. עובר בדיוק לקומיט שעבר `CI`.
2. `docker compose up -d --build --wait`: בונה, מעלה, ומחכה שכל השירותים בריאים.
3. טוען לזיכרון את המדריכים והפניות הישנות. מה שכבר נטען מדולג. אם `RAGFlow` למטה, זו אזהרה ולא כישלון.
4. בדיקת עשן (`deploy/smoke.py`): ארבעת השירותים עונים ל־`/health`, התחברות, וריצה תקינה אחת דרך הסימולטור שמסתיימת.

אם משהו נכשל, הריצה ב־`Actions` אדומה, והלוג מראה באיזה צעד.

הממשק: `http://<EC2_HOST>:8000`.

## בעיות נפוצות

- **`Permission denied (publickey)` ב־`CD`**: הסוד `EC2_SSH_KEY` חסר שורה, או ש־`EC2_USER` אינו `ubuntu`.
- **השרת הופעל מחדש וה־`CD` לא מתחבר**: אין כתובת קבועה (צעד `1`).
- **התראות לא מגיעות ל־`Cases`**: `SQS_QUEUE_URL` או `AWS_REGION` חסרים ב־`.env`, או שהתפקיד לא מחובר לשרת (צעד `3`).
- **חקירה מחזירה `AI_UNAVAILABLE`**: אין גישה למודל (צעד `4`), או שהתפקיד חסר `bedrock-mantle:CreateInference`.
- **"memory unavailable"**: `RAGFlow` לא רץ, או ש־`RAGFLOW_API_KEY` חסר.
- **`KNOWLEDGE_NOT_CONFIGURED` בטעינה**: אחת משתי ספריות הידע לא נוצרה ב־`RAGFlow`, או שהשם שלה שונה.
