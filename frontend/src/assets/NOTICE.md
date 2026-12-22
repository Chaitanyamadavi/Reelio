# Reelio video examples

- Clean Cut before and after use [Birds in a farm by Akum20](https://commons.wikimedia.org/wiki/File:Image_of_birds_chirping_in_a_farm.webm), marked CC0. Reelio shortened the clip and assembled the after example.
- Caption Studio uses an excerpt from Reelio’s Phase 12 landscape edit with [NASA Earth footage](https://commons.wikimedia.org/wiki/File:Earth_Illuminated-_ISS_Time-lapse_Photography.webm), identified there as a U.S. government public-domain work, and [LibriVox narration read by Phil Chenevert](https://librivox.org/the-time-machine-version-5-by-h-g-wells/), identified by LibriVox as public domain in the United States.
- Podcast Polish uses Reelio’s rendered speech fixture with original layout and the same LibriVox recording.
- Custom AI Edit shows Reelio’s original Fieldnotes product fixture. Cinematic Intro, Product Showcase and the homepage reel are existing Reelio outputs.
- The thirteen short-form template previews use original Fold Lamp graphics, synthesized narration, and synthesized percussion. The sources and renders are reproducible with `scripts/render_short_form_examples.py`. Narration is generated locally with libflite's SLT voice, and the sample caption word timings are proportional estimates within measured lines.
- The vertical background previews use the Clean Cut and Caption Studio footage credited above and three original animated scenes. Rebuild them locally with `scripts/render_background_examples.py`.
- The additional layout, anime, movie, podcast and esports examples use the Fold Lamp fixture and CC0 bird footage credited above. Regenerate them with `scripts/render_template_examples.py` using the production template compiler and local renderer.
