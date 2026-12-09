"""Avvio di Omissis come app per Mac: servizio locale + icona nella barra dei menu + pagina nel browser."""
import os, sys, threading, time, urllib.request, webbrowser
from pathlib import Path

PORT = int(os.environ.get("OMISSIS_PORT", "8765"))
URL = f"http://127.0.0.1:{PORT}/"
HERE = Path(__file__).resolve().parent


def already_running():
    try:
        urllib.request.urlopen(URL + "api/stato", timeout=1)
        return True
    except OSError:
        return False


def start_server():
    from . import server
    args = ["--models-manifest", str(HERE / "models.json"), "--tax", str(HERE.parent / "tassonomia_studi_professionali_v0.1.yaml"),
            "--port", str(PORT), "--device", os.environ.get("OMISSIS_DEVICE", "cpu"), "--no-browser"]
    threading.Thread(target=server.main, args=(args,), daemon=True).start()
    return server


def main():
    if already_running():                 # gia' aperta: mostra solo la pagina
        webbrowser.open(URL)
        return
    server = start_server()
    threading.Timer(1.5, lambda: webbrowser.open(URL)).start()
    try:
        import rumps
    except ImportError:                   # senza barra dei menu: resta attiva finche' non si chiude il processo
        while True:
            time.sleep(3600)

    class App(rumps.App):
        def __init__(self):
            super().__init__("Omissis", title="Ω", quit_button=None)
            self.stato = rumps.MenuItem("avvio…")
            self.menu = [rumps.MenuItem("Apri Omissis", callback=lambda _: webbrowser.open(URL)), None, self.stato, None,
                         rumps.MenuItem("Esci", callback=lambda _: rumps.quit_application())]

        @rumps.timer(2)
        def aggiorna(self, _):
            self.stato.title = "Stato: " + str(server.STATE.get("status", ""))

    App().run()


if __name__ == "__main__":
    main()
