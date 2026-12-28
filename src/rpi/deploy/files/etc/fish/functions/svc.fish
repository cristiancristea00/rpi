function svc --description 'Manage services: svc <action> <service>, or svc to list them'
    switch "$argv[1]"
        case ''
            rc-status
        case enable
            sudo rc-update add $argv[2] default
        case disable
            sudo rc-update del $argv[2]
        case '*'
            sudo rc-service $argv[2] $argv[1]
    end
end
