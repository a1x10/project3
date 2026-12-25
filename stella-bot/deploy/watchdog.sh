#!/bin/sh
# Сторож: следит за всеми контейнерами Стеллы. Упал — запускает, завис (unhealthy) — перезапускает,
# бот попросил перезапустить Evolution (WhatsApp «отвалился») — перезапускает.
# Работает отдельным контейнером (docker-compose.yml, служба watchdog), сети у него нет.
#
# Пауза (если контейнер нужно остановить руками):  touch data/watchdog/pause     снова следить: rm data/watchdog/pause
PROJECT="${PROJECT:-stella-whatsapp}"
DIR="${WATCH_DIR:-/data/watchdog}"      # общая с ботом папка: просьбы, события, «я жив»
STATE="${STATE_DIR:-/tmp/watchdog}"     # счётчики
INTERVAL="${INTERVAL:-30}"
NEED_BAD="${NEED_BAD:-3}"               # столько проверок подряд плохо — тогда чиним (обновление бота не мешаем)
GAP="${GAP:-300}"                       # пауза между перезапусками одной службы; дальше вдвое больше, до часа
mkdir -p "$DIR" "$STATE"
chmod 777 "$DIR" 2>/dev/null            # бот работает не от root

now() { date +%s; }
num() { n=$(cat "$1" 2>/dev/null); case "$n" in ''|*[!0-9]*) echo 0;; *) echo "$n";; esac; }

event() {  # бот прочитает и напишет владельцу
    echo "$(date '+%F %T') $1"
    echo "$(now)|$1" >> "$DIR/events.log"
    if [ "$(wc -l < "$DIR/events.log")" -gt 200 ]; then
        tail -n 100 "$DIR/events.log" > "$DIR/events.tmp" && mv "$DIR/events.tmp" "$DIR/events.log"
    fi
}

allowed() {  # можно ли сейчас чинить службу $1 (не чаще паузы, пауза растёт)
    last=$(num "$STATE/$1.last"); times=$(num "$STATE/$1.times"); passed=$(( $(now) - last ))
    if [ "$passed" -gt 7200 ]; then echo 0 > "$STATE/$1.times"; return 0; fi
    wait=$GAP; i=1
    while [ "$i" -lt "$times" ] && [ "$wait" -lt 3600 ]; do wait=$((wait * 2)); i=$((i + 1)); done
    [ "$wait" -gt 3600 ] && wait=3600
    [ "$passed" -ge "$wait" ]
}

fix() {  # $1 служба, $2 контейнер, $3 start|restart, $4 что случилось
    allowed "$1" || return 1
    now > "$STATE/$1.last"; echo $(( $(num "$STATE/$1.times") + 1 )) > "$STATE/$1.times"
    if out=$(timeout 120 docker "$3" "$2" 2>&1); then
        event "$1: $4 — перезапущено"
    else
        event "$1: $4 — перезапустить не вышло: $(echo "$out" | tr '\n|' '  ' | cut -c1-150)"
    fi
}

check() {
    now > "$DIR/heartbeat"
    [ -e "$DIR/pause" ] && return
    list=$(timeout 30 docker ps -a --filter "label=com.docker.compose.project=$PROJECT" \
        --filter "label=com.docker.compose.oneoff=False" \
        --format '{{.ID}}|{{.Label "com.docker.compose.service"}}|{{.State}}|{{.Status}}' 2>&1) || {
        echo "docker не отвечает: $list"; return; }

    asked=""
    [ -e "$DIR/restart-evolution" ] && asked=1
    echo "$list" > "$STATE/list"
    while IFS='|' read -r id service state status; do
        [ -n "$service" ] && [ "$service" != watchdog ] || continue
        if [ "$service" = evolution ] && [ -n "$asked" ] && [ "$state" = running ]; then
            if fix evolution "$id" restart "WhatsApp отвалился"; then rm -f "$DIR/restart-evolution"; fi
            continue
        fi
        bad=""; how=restart
        case "$state" in
            running) case "$status" in *"(unhealthy)"*) bad="программа зависла";; esac ;;
            exited|dead|created) bad="программа упала"; how=start ;;
            restarting) bad="программа падает при запуске" ;;
        esac
        if [ -z "$bad" ]; then echo 0 > "$STATE/$service.bad"; continue; fi
        # счёт ведём для конкретного контейнера: при обновлении он заменяется новым, и это не поломка
        [ "$(cat "$STATE/$service.id" 2>/dev/null)" = "$id" ] || echo 0 > "$STATE/$service.bad"
        echo "$id" > "$STATE/$service.id"
        n=$(( $(num "$STATE/$service.bad") + 1 )); echo "$n" > "$STATE/$service.bad"
        [ "$n" -ge "$NEED_BAD" ] && fix "$service" "$id" "$how" "$bad"
    done < "$STATE/list"

    used=$(df -P "$DIR" | awk 'NR==2 {gsub("%", "", $5); print $5}')
    if [ "${used:-0}" -ge 95 ] && [ $(( $(now) - $(num "$STATE/disk.last") )) -gt 21600 ]; then
        now > "$STATE/disk.last"
        event "на сервере почти кончилось место: занято ${used}% диска"
    fi
}

[ "$1" = once ] && { check; exit 0; }
trap 'exit 0' TERM INT
echo "сторож: слежу за $PROJECT, проверка раз в $INTERVAL с"
while :; do check; sleep "$INTERVAL" & wait $!; done
