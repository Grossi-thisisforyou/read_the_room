#!/usr/bin/env bash
# The two extra language models of the room (Baby, 2026-12-01: "a larger model for advanced speech
# which slips in when the conversation gets more complex, the smaller model still answering quick",
# and "all the time in the background another model, maybe even more capable").
#
#   ij-words      port 8080   the quick voice (Qwen2.5 1.5B), already there, not touched here
#   ij-words-big  port 8083   the larger voice: questions and deeper turns (Qwen3 4B, else Qwen2.5 3B)
#   ij-mind       port 8082   the background mind: gathers, storm image ideas, the poem (Qwen2.5 7B)
#   (8081 is the eyes' model and is left alone.)
#
# Put the .gguf files into ~/models first, then:   sudo bash install_minds.sh
# The show finds each one by itself within 15 s and works with none, one or both. The 7B is left
# off (2026-12-01: with it the Pi ran out of memory and got slow; the show does not need it); say
# sudo bash install_minds.sh --mind  to switch it on anyway.  --off removes both again.
set -u
WHO="${SUDO_USER:-pi}"
H=$(eval echo "~$WHO")
say() { echo "[minds] $*"; }
[[ $EUID -eq 0 ]] || { say "please run with sudo"; exit 1; }
BIN=/usr/local/bin/ij-llama-server
[[ -x $BIN ]] || { say "!! $BIN is missing (the language model program); nothing changed"; exit 1; }
MODE="${1:-}"

if [[ $MODE == --off ]]; then
  systemctl disable --now ij-words-big.service ij-mind.service >/dev/null 2>&1
  say "both extra models are off; the small one does everything"; exit 0
fi

pick() {            # the first file in ~/models that matches one of the patterns (any upper/lower case)
  local p f
  for p in "$@"; do
    f=$(find "$H/models" -maxdepth 2 -iname "$p" ! -iname "*.part" -size +100M 2>/dev/null | sort | head -1)
    [[ -n $f ]] && { echo "$f"; return; }
  done
}
BIG=$(pick "*qwen3-4b*.gguf" "*qwen3*4b*.gguf" "*qwen2.5-3b*.gguf" "*3b*instruct*.gguf")
MIND=$(pick "*qwen2.5-7b*q4_k_m.gguf" "*qwen2.5-7b*-00001-of-*.gguf" "*7b*instruct*.gguf")

unit() {            # name, description, model file, port, threads, nice, weight, context
  cat > "/etc/systemd/system/$1.service" <<EOF
[Unit]
Description=Infinite Jest: $2 (only reachable from the Pi itself)
After=local-fs.target
[Service]
User=$WHO
ExecStart=$BIN -m $3 --host 127.0.0.1 --port $4 -t $5 -c $8 --no-webui
Nice=$6
# the core plan (soft walls): core 0 is the show's; the models share the other three
CPUAffinity=1 2 3
CPUWeight=$7
Restart=on-failure
RestartSec=30
[Install]
WantedBy=multi-user.target
EOF
}

answers() {         # does the model on this port load and give a real answer? (waits up to $2 seconds)
  local port=$1 left=$2 out
  while (( left > 0 )); do
    if curl -fsS -m 3 "http://127.0.0.1:$port/health" >/dev/null 2>&1; then
      out=$(curl -fsS -m 90 "http://127.0.0.1:$port/v1/chat/completions" -H 'Content-Type: application/json' \
            -d '{"messages":[{"role":"user","content":"Say the word yes."}],"max_tokens":12}' 2>/dev/null)
      # an answer with some text in it, and no thinking block left in it
      if echo "$out" | grep -q '"content":"[^"]' && ! echo "$out" | grep -q '<think>'; then return 0; fi
      return 1
    fi
    sleep 5; left=$(( left - 5 ))
  done
  return 1
}
start_big() {
  # (it works beside the talk now: the quick voice on 8080 keeps the processor when both want it)
  unit ij-words-big "the larger voice ($(basename "$1"))" "$1" 8083 3 5 100 4096
  systemctl daemon-reload; systemctl enable ij-words-big.service >/dev/null 2>&1; systemctl restart ij-words-big.service
}
if [[ -n $BIG ]]; then
  start_big "$BIG"
  say "larger voice: starting $(basename "$BIG") on port 8083, asking it one thing (up to two minutes)..."
  if answers 8083 120; then
    say "larger voice: on, port 8083 ($(basename "$BIG")), and it answers"
  else
    # the program on the Pi may be too old for this model (Qwen3 needs a newer one): the next one down
    ALT=$(pick "*qwen2.5-3b*.gguf" "*3b*instruct*.gguf")
    if [[ -n $ALT && $ALT != "$BIG" ]]; then
      say "!! $(basename "$BIG") did not load or did not answer properly; using $(basename "$ALT") instead"
      BIG=$ALT; start_big "$BIG"
      if answers 8083 120; then say "larger voice: on, port 8083 ($(basename "$BIG")), and it answers"
      else say "!! $(basename "$BIG") does not answer either; larger voice off"; systemctl disable --now ij-words-big.service >/dev/null 2>&1; fi
    else
      say "!! $(basename "$BIG") did not load or answer, and there is no other model; larger voice off"
      systemctl disable --now ij-words-big.service >/dev/null 2>&1
    fi
  fi
else
  say "larger voice: no model file in ~/models yet (looked for qwen3-4b and qwen2.5-3b); the small one answers everything"
fi

# Measured in a rehearsal (2026-12-01): with the 7B on, memory was at its limit (1.9 GB left, swap in
# use) and everything got slow. It is left off unless asked for with --mind; the show does not need it.
if [[ -n $MIND && $MODE != --mind ]]; then
  systemctl disable --now ij-mind.service >/dev/null 2>&1
  say "background mind (7B): left off. The larger voice does its work. To switch it on anyway: sudo bash install_minds.sh --mind"
elif [[ -n $MIND && $MODE != --no-mind ]]; then
  sleep 8                                               # let the larger voice take its memory first
  need=$(( $(stat -c %s "$MIND") / 1048576 + 1800 ))    # the file plus room to work and for the painter
  free=$(awk '/MemAvailable/ {print int($2/1024)}' /proc/meminfo)
  if [[ $MODE == --mind || $free -ge $need ]]; then
    unit ij-mind "the background mind ($(basename "$MIND"))" "$MIND" 8082 2 12 40 4096
    systemctl daemon-reload; systemctl enable ij-mind.service >/dev/null 2>&1; systemctl restart ij-mind.service
    say "background mind: on, port 8082 ($(basename "$MIND")); $free MB were free, it needs about $need MB"
  else
    systemctl disable --now ij-mind.service >/dev/null 2>&1
    say "background mind: NOT switched on. Only $free MB are free and it needs about $need MB with the painter."
    say "   The larger voice does its work instead. To try it anyway: sudo bash install_minds.sh --mind"
  fi
elif [[ -z $MIND ]]; then
  say "background mind: no 7B model file in ~/models (the larger voice, or the small one, does its work)"
else
  systemctl disable --now ij-mind.service >/dev/null 2>&1
  say "background mind: left off as asked"
fi
sleep 4
for p in 8080 8083 8082; do
  if curl -fsS -m 3 "http://127.0.0.1:$p/health" >/dev/null 2>&1; then say "port $p: answering"; else say "port $p: not answering (yet; a big model takes up to a minute to load)"; fi
done
say "memory now: $(awk '/MemAvailable/ {print int($2/1024)}' /proc/meminfo) MB free. Check it once more while a picture is being painted."
