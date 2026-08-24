# Versión 1 (obsoleta)

`dashboard_v1.py` es el MVP original: un único fichero de 2.037 líneas que generaba el
dashboard. Se conserva solo como referencia histórica; **no se ejecuta ni se mantiene**.

Se sustituyó por el paquete `rd/` en agosto de 2026 porque acumulaba 22 errores de
cálculo verificados, entre ellos:

- El CPL total sumaba el gasto de todas las campañas pero los leads solo de las que
  reportan evento de lead, inflándolo ×3,9.
- Tres definiciones distintas y contradictorias de "coste por reunión" en el mismo
  documento (130 € / 294 € / 140 €).
- El embudo deducía por qué etapas había pasado un lead a partir de su etapa actual, lo
  que producía conversiones del 100 % que no existían.
- Contaba oportunidades como si fueran personas (6.654 oportunidades sobre 6.080
  contactos, hasta 11 por persona).
- Repartía el gasto de Meta entre leads que no venían de Meta, dando un CPL de 5,88 €
  cuando el real era de 70,30 €.

El diagnóstico completo está en el plan de rediseño.
