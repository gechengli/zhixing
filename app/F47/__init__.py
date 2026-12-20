"""The desktop adapter wraps the combined route with exam.dispatch."""
import threading
from .engine import Exam,ROOT

def install(service):
    exam=Exam(service.HOME,service.TOOL)
    read=lambda p:(ROOT/p).read_text(encoding='utf-8')
    shell=read('exam.html').replace('/*EDITOR_JS*/',read('editor.js')).replace('/*EDITOR_CSS*/',read('editor.css')).encode()
    home=service.HTML
    parent=service.Handler
    class ExamHandler(parent):
        def do_GET(self):
            if self.path not in ('/','/exam') or not self.valid_host():return self.reply({},403)
            with exam.lock:
                return self.reply(shell if service.desktop.accepted and (self.path=='/exam' or exam.poll()) else home)
    service.Handler=ExamHandler
    threading.Thread(target=exam.watch,daemon=True).start()
    return exam
