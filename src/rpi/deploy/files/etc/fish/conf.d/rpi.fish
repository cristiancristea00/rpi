# Short forms for this Raspberry Pi. fish shows the full command before it runs.

status is-interactive
or return

# Docker needs root, and the user is not in its group on purpose: members of
# that group can become root without a password.
abbr --add dcupd sudo docker compose up --detach
abbr --add dcdn sudo docker compose down
abbr --add dcps sudo docker compose ps
abbr --add dclf sudo docker compose logs --follow
abbr --add dcpull sudo docker compose pull
abbr --add dcrestart sudo docker compose restart
abbr --add dce sudo docker compose exec
abbr --add dps sudo docker ps
abbr --add dpsa sudo docker ps --all
abbr --add dlo sudo docker logs
abbr --add dils sudo docker image ls
abbr --add dst sudo docker start
abbr --add drs sudo docker restart
abbr --add dstats sudo docker stats
abbr --add lzd sudo lazydocker

abbr --add apa sudo apk add
abbr --add apd sudo apk del
abbr --add aps apk search
abbr --add apu sudo apk upgrade --update-cache
abbr --add apw apk info --who-owns

abbr --add tss tailscale status
abbr --add tsip tailscale ip
abbr --add tsping tailscale ping
