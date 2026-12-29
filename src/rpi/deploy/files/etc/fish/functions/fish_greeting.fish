function fish_greeting --description 'Show the state of this Raspberry Pi at login'
    # Only once per login, not in every shell that is started inside it. The terminals of Rex belong to its server, so
    # they have no trace of SSH.
    status is-login
    and begin
        set --query SSH_CONNECTION
        or set --query REX_BLOCK
    end
    and command --query fastfetch
    or return

    # The addresses do not fit beside the image in a narrower terminal.
    set --local options
    test $COLUMNS -ge 100
    or set options --logo none

    fastfetch $options
end
