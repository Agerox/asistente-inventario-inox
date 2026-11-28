"""Mide la busqueda vectorial del catalogo con el banco de frases coloquiales.

Uso:  python -m eval.evaluar_catalogo        (necesita el indice: python -m asistente.vectorizar)

Imprime, por frase, los 3 grados devueltos y si aciertan, y al final el % de aciertos
top-1 y top-3. Para el pitch y para decidir cambios en el troceado o el modelo de embeddings.
"""

import sys
from pathlib import Path

import yaml

from asistente.datos import ErrorDatos, crear_inventario

RUTA_FRASES = Path(__file__).resolve().parent / "frases_catalogo.yaml"


def evaluar(inv, frases: list[dict]) -> dict:
    """Aciertos top-1 y top-3 de la busqueda vectorial sobre el banco de frases."""
    filas, top1, top3, con_respuesta = [], 0, 0, 0
    for caso in frases:
        resultado = inv.buscar_catalogo(caso["frase"], k=3)
        ens = [r["en"] for r in resultado]
        aceptables = set(caso.get("aceptables", []))
        acierto1 = bool(ens) and ens[0] in aceptables
        acierto3 = bool(aceptables & set(ens))
        if not caso.get("sin_respuesta"):
            con_respuesta += 1
            top1 += acierto1
            top3 += acierto3
        filas.append({"frase": caso["frase"], "sin_respuesta": caso.get("sin_respuesta", False),
                      "top1": acierto1, "top3": acierto3,
                      "resultado": [(r["grado"], r["en"], r["similitud"]) for r in resultado],
                      "evidencia": resultado[0]["evidencias"][0]["texto"] if resultado else ""})
    return {"filas": filas, "top1": top1 / con_respuesta, "top3": top3 / con_respuesta, "n": con_respuesta}


def main() -> int:
    try:
        inv = crear_inventario()
        frases = yaml.safe_load(RUTA_FRASES.read_text(encoding="utf-8"))["frases"]
        r = evaluar(inv, frases)
    except ErrorDatos as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1
    for f in r["filas"]:
        marca = "  ··" if f["sin_respuesta"] else (" OK " if f["top1"] else (" ~3 " if f["top3"] else " XX "))
        devueltos = " | ".join(f"{g} {en} ({s:.2f})" for g, en, s in f["resultado"])
        print(f"[{marca}] {f['frase'][:52]:52} -> {devueltos}")
    print(f"\nAciertos: top-1 {r['top1']:.0%} · top-3 {r['top3']:.0%} ({r['n']} frases con respuesta)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
