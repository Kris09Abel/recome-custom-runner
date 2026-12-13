# recome-custom-runner

Runner **público** que convierte los episodios personalizados de RecoMe.

Esta público a propósito: GitHub da minutos ilimitados en repos públicos y solo
2000 al mes en privados, y una conversión de 4 calidades se come esa cuota en dos
episodios.

Aquí no vive nada del usuario. El video de entrada y el estado de cada trabajo
están en el repo privado `recome-custom`; este repo solo tiene el workflow y el
código que lo ejecuta, y lo lee todo con un token de solo lectura sobre ese repo.

## Cómo funciona

1. La app sube el video a un Release del repo privado y lanza `custom.yml` aquí.
2. El runner descarga el video, codifica la escalera de calidades, lo sube a los
   hosts y lo publica en el panel.
3. En cada paso escribe `status/<job>.json` en la rama `status` del repo privado.
4. Al terminar, el Release se borra solo.

## Nombre de los videos

```
Naruto - E07.mp4
Naruto E07 1080p.mkv
Naruto - Episodio 7.mp4
Naruto - 07.mp4
```

El número de episodio va en el nombre; el anime se elige en la app.

## Configuración

Variable `DATA_REPO` = `Kris09Abel/recome-custom`, y los secretos
`DATA_TOKEN`, `CODE_REPO_TOKEN` y los `RECOME_*` de hosts, panel y SSH.

## Tests

```
python -m unittest discover -s tests
```
