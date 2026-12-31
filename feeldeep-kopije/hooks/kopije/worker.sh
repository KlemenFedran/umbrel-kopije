#!/bin/sh
# Dela kopije baze. Bazo samo bere. Gesla nikoli ne izpise.
umask 077
CONFIG=${CONFIG_DIR:-/config}; STATE=${STATE_DIR:-/state}; OUT=${BACKUP_DIR:-/backups}
BACKUP_AT=${BACKUP_AT:-0330}; KEEP_DAYS=${KEEP_DAYS:-90}; CHECK_TABLES=${CHECK_TABLES:-}
TICK=${TICK:-5}; RETRY_AFTER=${RETRY_AFTER:-3600}; MAX_TRIES=${MAX_TRIES:-3}
ERR=/tmp/kopija-napaka.$$

put() { printf '%s\n' "$2" > "$STATE/$1.tmp" && mv "$STATE/$1.tmp" "$STATE/$1"; }
get() { cat "$STATE/$1" 2>/dev/null; }
say() { echo "$(date '+%Y-%m-%d %H:%M:%S') $*"; }
fail() {
  put last_error "$(date '+%Y-%m-%d %H:%M')  $1"; say "NAPAKA: $1"
  rm -f "$ERR"; put running ""; return 1
}
count_rows() {
  pg_restore --data-only --schema=public --table="$2" -f - "$1" |
    awk '/^COPY /{f=1;next} /^\\\.$/{f=0} f{n++} END{print n+0}'
}

# $1 = auto | rocno
backup() {
  put running "$(date '+%Y-%m-%d %H:%M')"; say "kopija: $1"
  [ -s "$CONFIG/uri" ] && [ -s "$CONFIG/password" ] || { fail "Naslov ali geslo baze še ni vpisano."; return 1; }
  # Zascita pred napacno mapo: v pravi je ze vsaj ena kopija.
  ls "$OUT"/feeldeep-*.dump >/dev/null 2>&1 || { fail "Mapa za kopije ni prava ali ni dosegljiva."; return 1; }
  f="$OUT/feeldeep-$1-$(date +%Y-%m-%d-%H%M%S).dump"
  if ! PGPASSWORD="$(cat "$CONFIG/password")" PGSSLMODE=require PGCONNECT_TIMEOUT=30 \
      pg_dump "$(cat "$CONFIG/uri")" --no-password --format=custom \
      --schema=public --schema=auth --file="$f.delno" 2>"$ERR"; then
    rm -f "$f.delno"
    if grep -q 'password authentication failed' "$ERR"; then m="Baza je zavrnila geslo."
    elif grep -qE 'could not translate|timeout|refused|unreachable' "$ERR"; then m="Baza ni dosegljiva."
    elif grep -q 'No space left' "$ERR"; then m="Na disku ni prostora."
    else m="pg_dump ni uspel: $(tail -n 1 "$ERR" | cut -c1-200)"; fi
    fail "$m"; return 1
  fi
  pg_restore -f /dev/null "$f.delno" 2>"$ERR" || { rm -f "$f.delno"; fail "Kopija ni bila berljiva, zato ni shranjena."; return 1; }
  counts=""
  for t in $CHECK_TABLES; do
    n=$(count_rows "$f.delno" "$t")
    [ "$n" -gt 0 ] || { rm -f "$f.delno"; fail "V kopiji je tabela $t prazna ali manjka, zato ni shranjena."; return 1; }
    counts="$counts$t: $n  "
  done
  mv "$f.delno" "$f" || { rm -f "$f.delno"; fail "Kopije ni bilo mogoče shraniti."; return 1; }
  put last_ok_epoch "$(date +%s)"; put last_ok "$(date '+%Y-%m-%d %H:%M')"
  put last_file "$(basename "$f")"; put last_counts "$counts"; put last_error ""
  # Po uspehu pobrise samo stare samodejne kopije, rocnih nikoli.
  find "$OUT" -maxdepth 1 -type f -name 'feeldeep-auto-*.dump' -mtime +"$KEEP_DAYS" -exec rm -f {} \;
  rm -f "$ERR"; put running ""; say "uspeh: $(basename "$f") $counts"
}

put running ""
rm -f "$OUT"/feeldeep-*.dump.delno
trap 'exit 0' TERM INT
say "pripravljen"
while :; do
  date +%s > "$STATE/heartbeat"
  today=$(date +%Y-%m-%d)
  if [ -e "$STATE/request" ]; then
    rm -f "$STATE/request"
    [ "$(get try_day)" = "$today" ] || { put try_day "$today"; put tries 0; }
    # Rocna kopija po uri za samodejno velja tudi kot dnevna; po napaki samodejna pocaka.
    if backup rocno; then
      [ "$(date +%H%M)" -lt "$BACKUP_AT" ] || put auto_day "$today"
    fi
    put next_try $(($(date +%s) + RETRY_AFTER))
  fi
  now=$(date +%s)
  if [ -s "$CONFIG/uri" ] && [ -s "$CONFIG/password" ] &&
     [ "$(date +%H%M)" -ge "$BACKUP_AT" ] && [ "$(get auto_day)" != "$today" ]; then
    [ "$(get try_day)" = "$today" ] || { put try_day "$today"; put tries 0; put next_try 0; }
    tries=$(get tries)
    if [ "$tries" -lt "$MAX_TRIES" ] && [ "$now" -ge "$(get next_try)" ]; then
      put tries $((tries + 1)); put next_try $((now + RETRY_AFTER))
      backup auto && put auto_day "$today"
    fi
  fi
  sleep "$TICK" & wait $!
done
