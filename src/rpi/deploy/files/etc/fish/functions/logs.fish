function logs --description 'Follow a log: docker, maintenance, rex, system, tailscale, updates, or a container'
    switch "$argv[1]"
        case docker
            set --function file /var/log/docker.log
        case maintenance
            set --function file /var/log/rpi/maintenance.log
        case rex
            set --function file /var/log/rpi/rex.log
        case system ''
            set --function file /var/log/messages
        case tailscale
            set --function file /var/log/tailscaled.log
        case updates
            set --function file /var/log/rpi/update.log
        case '*'
            sudo docker logs --follow --tail 100 $argv[1]
            return
    end

    sudo tail -n 100 -F $file
end
