"""Adapter for the shared semantic API. Java is optional."""
import semantic_pyjs
try:
    import semantic_java
except ImportError:
    semantic_java = None

def available():
    result = semantic_pyjs.available()
    if semantic_java:
        result.update(semantic_java.available())
    return result

def query(data):
    if data.get('lang') == 'java' and semantic_java:
        return semantic_java.query(data)
    return semantic_pyjs.query(data)

def close():
    semantic_pyjs.close()
    if semantic_java:
        semantic_java.close()
