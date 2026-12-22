# Развёртывание «Числовой битвы» на VPS

Приложению нужны: Linux-сервер (подойдёт любой VPS с Ubuntu 22.04+/Debian 12+, 1 ГБ RAM достаточно) и Python 3.11+ либо Docker. Порт по умолчанию — 3000 (меняется переменной `PORT`).

Структура проекта, которую нужно перенести:
```
calculator-game/
├── server.py          # сервер FastAPI
├── requirements.txt   # fastapi, uvicorn
├── Dockerfile         # для контейнерного запуска
└── public/index.html  # страница игры
```
(scores.json создаётся сервером автоматически; локальные `.venv`, тесты и скриншоты переносить не нужно.)

---

## Способ 1 — Docker (рекомендуется)

### 1. Перенести проект на VPS
По git (если проект в репозитории):
```bash
git clone <ваш-репозиторий> ~/bitva
```
Или просто скопировать папку с вашего компьютера (в PowerShell Windows, из родительской папки проекта):
```powershell
scp -r calculator-game user@IP_VPS:~/bitva
```

### 2. Установить Docker (если ещё не установлен)
Подключитесь к серверу (`ssh user@IP_VPS`) и выполните:
```bash
curl -fsSL https://get.docker.com | sudo sh
```

### 3. Собрать и запустить
```bash
cd ~/bitva
sudo docker build -t chislovaya-bitva .
sudo docker run -d --name bitva --restart unless-stopped \
  -p 3000:3000 \
  -v bitva-data:/data \
  chislovaya-bitva
```
- `-v bitva-data:/data` — рейтинг хранится в томе и **не теряется** при пересборке контейнера;
- `--restart unless-stopped` — автозапуск после перезагрузки сервера и при падениях.

### 4. Открыть порт
```bash
sudo ufw allow 3000/tcp    # если используете ufw
```
Если у хостера есть панель firewall/security groups (Hetzner Cloud, AWS и т.п.) — откройте там TCP 3000 тоже.

### 5. Проверить
Откройте в браузере `http://IP_ВАШЕГО_VPS:3000` — должна загрузиться игра с целью дня.
Логи: `sudo docker logs -f bitva`.

### 6. Обновление версии
Загрузите новые файлы на сервер (scp / git pull), затем:
```bash
cd ~/bitva
sudo docker build -t chislovaya-bitva .
sudo docker rm -f bitva
sudo docker run -d --name bitva --restart unless-stopped -p 3000:3000 -v bitva-data:/data chislovaya-bitva
```
Результаты игроков сохраняются (лежат в томе `bitva-data`).

### 7. Результаты и бэкап
```bash
sudo docker exec bitva cat /data/scores.json                  # посмотреть рейтинг
sudo docker cp bitva:/data/scores.json ./scores-backup.json   # забрать копию
```

---

## Способ 2 — без Docker (systemd + venv)

Нужен Python 3.11+ (`python3 --version`).

```bash
sudo apt update && sudo apt install -y python3-venv
cd ~/bitva                     # путь к проекту
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

Создайте файл `/etc/systemd/system/bitva.service` (подставьте свой путь и пользователя):
```ini
[Unit]
Description=Числовая битва (FastAPI)
After=network.target

[Service]
WorkingDirectory=/home/user/bitva
ExecStart=/home/user/bitva/.venv/bin/python server.py
Environment=PORT=3000
Restart=always
User=user

[Install]
WantedBy=multi-user.target
```

Активируйте:
```bash
sudo systemctl daemon-reload
sudo systemctl enable --now bitva
sudo systemctl status bitva    # должно быть active (running)
journalctl -u bitva -f         # логи
```
Результаты пишутся в `scores.json` рядом с `server.py` — для бэкапа достаточно копировать этот файл.

---

## Домен и HTTPS (по желанию)

Без домена игра уже работает по `http://IP:3000`. Если есть домен (например, `bitva.example.com`):

1. Создайте A-запись домена → IP вашего VPS.
2. Поставьте Caddy (сам выдаёт HTTPS-сертификат автоматически):
```bash
sudo apt install -y debian-keyring debian-archive-keyring apt-transport-https curl
curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/gpg.key' | sudo gpg --dearmor -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
echo "deb [signed-by=/usr/share/keyrings/caddy-stable-archive-keyring.gpg] https://dl.cloudsmith.io/public/caddy/stable/deb/debian any-version main" | sudo tee /etc/apt/sources.list.d/caddy-stable.list
sudo apt update && sudo apt install -y caddy
```
3. В `/etc/caddy/Caddyfile` запишите:
```
bitva.example.com {
    reverse_proxy localhost:3000
}
```
4. Откройте порты и перезагрузите: `sudo ufw allow 80,443/tcp && sudo systemctl reload caddy`.

После этого игра доступна по адресу `https://bitva.example.com` с автоматическим HTTPS.

---

## Примечания

- Цель дня обновляется в полночь по Москве (UTC+3, зашито в коде) — часовой пояс сервера не важен.
- Файлы данных: `scores.json` (соревновательный режим), `freedata.json` (свободная игра) и `secret.json` (ключ подписи токенов, создаётся автоматически при первом запуске). Все лежат рядом с сервером (в Docker — в томе `/data`); бэкапьте их вместе. Результаты хранятся бессрочно — на них работает топ «за всё время».
- Анти-чит и серия: сервер отклоняет заведомо невозможное число действий (минимум по сложности: лёгкая 2, средняя 3, сложная 4 — по статистике оптимумов `tune_points.py`). Ежедневная серия считается на сервере (`/api/streak`): выходные серию не рвут, но считаются, если сыграны; на клиенте кнопка 📋 копирует результат или вызов друзьям (есть и в окне победы). Личный лучший результат за сегодня — `/api/mybest`.
- Баллы: очки = балл сложности × `SCORE_SCALE` ÷ действия (константы в `server.py`: `POINTS` — лёгкая 50 · средняя 100 · сложная 200, `SCORE_SCALE` = 5; эффективные 250/500/1000). Чем выше сложность, тем больше очков: типичное решение даёт ~70 / ~100 / ~150 очков соответственно, максимум ~125 / ~166 / ~250. Статистика для подбора — скрипт `python tune_points.py`. Пересчёт очков вынесен в отдельный файл `rescore.py`: `python rescore.py` — пересчитать и записать, `python rescore.py --dry-run` — превью без записи (константы берутся из `server.py`; если сервер был запущен, перезапусти его после пересчёта, иначе он перезапишет файлы старыми данными из памяти). При старте сервер пересчитывает очки сам — при переносе на новый сервер парсить/пересчитывать ничего не нужно.
- Подсказки (только свободная игра): таблица оптимумов `par.json` (~3 МБ) генерируется скриптом `python make_par.py` (занимает пару секунд) и копируется в Docker-образ. Каждая выданная подсказка (`/api/hint`, только по токену выданного числа) стоит `HINT_COST` = 25 очков и вычитается из результата за это число; учёт подсказок — на сервере, клиенту таблица не отдаётся.
- Достижения: 26 наград (первая победа, серии 3/7/30 рабочих дней, оптимум/бриллиант/пять оптимумов/оптимум в выражении по par.json, рекорд дня, первое место ежедневное и в свободной игре, 10/50 чисел и 5 за день в свободной игре, десять дней побед, три сложности за день, 100+/500+ очков за день, ярусы очков за карьеру 1000/2500/5000/10000, первая победа в выражении, сова/жаворонок по времени решения, решение с подсказкой). Выдаются сервером после решений, хранятся в `achievements.json` рядом с scores.json (в Docker — в томе /data), список и статус — `/api/achievements`. При старте сервер доначисляет достижения, уже истинные по истории (для игравших до системы достижений; «Любопытный» задним числом не начисляется — использование подсказок не хранится в записях).
- Базовая защита от списаний уже есть: очки считает сервер, результаты быстрее 3 секунд отклоняются, имя проверяется. Для серьёзного турнира можно добавить лимит запросов на IP — скажите, если нужно.
- Одна копия сервера выдержит десятки одновременных игроков; при тысячах понадобится SQLite/Redis и несколько воркеров — это отдельная задача.