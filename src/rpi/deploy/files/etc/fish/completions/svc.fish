complete --command svc --no-files
complete --command svc --condition 'test (count (commandline -opc)) -eq 1' \
    --arguments 'disable enable reload restart start status stop'
complete --command svc --condition 'test (count (commandline -opc)) -eq 2' \
    --arguments '(path basename /etc/init.d/*)'
