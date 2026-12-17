import argparse
from .server import Lab

parser = argparse.ArgumentParser(description='RelayLab • local webhook reliability lab')
parser.add_argument('--port', type=int, default=8765)
parser.add_argument('--db', default='relay.sqlite')
args = parser.parse_args()
with Lab(args.db, args.port) as server:
    server.start_workers()
    print(f'RelayLab running at http://127.0.0.1:{server.server_port}', flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
