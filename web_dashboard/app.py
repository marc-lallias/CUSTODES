"""Application entry point.

Wires the pieces together and starts the server:

    DemoSceneSource ->(geometry)-> PyDeckMap ->(layers)-> Dashboard
                                                              |
                                              socket_events (real-time)
                                                              |
                                                        Flask + SocketIO

To use your own data, replace ``DemoSceneSource`` with your ``SceneSource``
implementation (see scene_source.py). Nothing else here changes.
"""

from __future__ import annotations

from flask import Flask, jsonify, render_template
from flask_socketio import SocketIO

from config import Config
from dashboard import Dashboard
from py_deck_map import PyDeckMap
from realtime import SpherePusher
from scene_source import DemoSceneSource
from socket_events import register_socket_events


def create_app() -> tuple[Flask, SocketIO]:
    app = Flask(__name__)
    app.config.from_object(Config)

    # threading async mode keeps dependencies minimal and is plenty for a
    # control dashboard. For many concurrent clients, switch to eventlet/gevent.
    socketio = SocketIO(app, cors_allowed_origins="*", async_mode="threading")

    # Browser-side settings (GeoServer WMS overlay + terrain DEM) handed to the
    # client on connect. app.py owns config; the client just consumes it.
    client_config = {
        "geoserver": {
            "wmsBaseUrl": Config.GEOSERVER_WMS_URL,
            "layers": Config.GEOSERVER_WMS_LAYERS,
        },
        "terrain": {
            "demUrl": Config.TERRAIN_DEM_URL,
        },
    }

    # Compose the scene -> map -> dashboard chain, plus the real-time pusher.
    scene = DemoSceneSource()
    dashboard = Dashboard(PyDeckMap(scene), client_config=client_config)
    sphere = SpherePusher(socketio, scene, hz=Config.SPHERE_HZ)

    register_socket_events(socketio, dashboard, sphere)

    @app.route("/")
    def index():
        return render_template("index.html")

    # HTTP control for the push demo — handy for a quick manual test:
    #   curl -X POST http://localhost:5000/api/sphere/start
    #   curl -X POST http://localhost:5000/api/sphere/stop
    @app.route("/api/sphere/<action>", methods=["POST"])
    def sphere_control(action: str):
        if action == "start":
            sphere.start()
            socketio.emit("sphere_state", {"running": True})
        elif action == "stop":
            sphere.stop()
            socketio.emit("sphere_state", {"running": False})
        else:
            return jsonify(error="unknown action; use start|stop"), 400
        return jsonify(running=sphere.running)

    # --- Future: serve video clips ---------------------------------------
    # Uncomment to stream files from the mounted VIDEO_FOLDER. Keep the
    # send_from_directory call so paths can't escape the folder.
    #
    # from flask import send_from_directory
    #
    # @app.route("/videos/<path:filename>")
    # def videos(filename):
    #     return send_from_directory(app.config["VIDEO_FOLDER"], filename)

    return app, socketio


app, socketio = create_app()


if __name__ == "__main__":
    # allow_unsafe_werkzeug lets the bundled dev server run inside Docker.
    # Use a production server (gunicorn + eventlet) for real deployments.
    socketio.run(
        app,
        host=Config.HOST,
        port=Config.PORT,
        allow_unsafe_werkzeug=True,
    )
