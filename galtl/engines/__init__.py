"""內建引擎。每個子套件在被匯入時自行 @register（寫在它的 __init__.py）。"""
import importlib
import pkgutil


def load_all() -> None:
    """匯入 galtl/engines/ 下所有子套件，讓內建引擎完成註冊。重複呼叫無副作用。"""
    for mod in pkgutil.iter_modules(__path__):
        if mod.ispkg:
            importlib.import_module(f"{__name__}.{mod.name}")
