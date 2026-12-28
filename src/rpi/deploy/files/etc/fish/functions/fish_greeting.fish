function fish_greeting --description 'Show the state of this Raspberry Pi at login'
    # Only once per login, not in every shell that is started inside it.
    status is-login
    and set --query SSH_CONNECTION
    and command --query fastfetch
    and fastfetch --config /etc/rpi/fastfetch.jsonc
end
