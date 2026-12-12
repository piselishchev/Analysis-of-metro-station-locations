"""Start the local Windows edition on a free loopback port and open its tab."""
import os
import webbrowser

from werkzeug.serving import make_server

from app import create_app


def main():
    app = create_app()
    with make_server("127.0.0.1", 0, app, threaded=True) as server:
        url = f"http://127.0.0.1:{server.server_port}/"
        print(f"Metro Future · Нижний Новгород\n{url}", flush=True)
        print("Чтобы завершить работу, закройте это окно.", flush=True)
        if not os.environ.get("METRO_NO_BROWSER") and not webbrowser.open(url):
            print("Скопируйте адрес выше в браузер.", flush=True)
        server.serve_forever()


if __name__ == "__main__":
    main()
