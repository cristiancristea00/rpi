function compose --description 'Run Docker Compose for a project in /srv/compose'
    set --local project /srv/compose/$argv[1]

    if test (count $argv) -lt 2; or not test -f $project/compose.yaml
        echo 'Usage: compose <project> <command>, such as: compose blog logs --follow' >&2
        echo Projects: (path basename (path dirname /srv/compose/*/compose.yaml)) >&2
        return 1
    end

    sudo docker compose --project-directory $project $argv[2..]
end
