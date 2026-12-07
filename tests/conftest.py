# deixa "import autonomia" funcionar ao rodar o pytest da raiz do projeto
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
