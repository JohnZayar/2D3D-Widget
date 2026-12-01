module.exports = {
  apps: [{
    name: 'my2d-server',
    script: 'server.py',
    interpreter: 'python3',
    cwd: '/root/my2d-server',
    args: '--port 8091 --state /root/my2d-server/state.json',
    autorestart: true,
    watch: false,
    max_memory_restart: '200M',
    out_file: '/root/my2d-server/out.log',
    error_file: '/root/my2d-server/err.log'
  }]
};
