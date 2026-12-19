# /// script
# dependencies = ["pygame-ce", "pytmx"]
# ///
"""Web / asyncio entry point for the example game.

* Desktop (blocking loop): ``python example/local_main.py``
* Web build: ``pygbag --build --disable-sound-format-error main.py``
  (run from the repository root; the bundle is written to ``build/web``)
* Local asyncio loop: ``python main.py``
"""

from asyncio import run

from example.game import GAME

run(GAME.start_web())
