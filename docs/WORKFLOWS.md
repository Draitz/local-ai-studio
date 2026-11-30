Local AI Studio – workflow guide

The library reads every JSON file directly from the workflows folder
({workspace}/workflows). Add, rename or remove your own ComfyUI workflows there
and press "Refresh" in the studio.

- GUI documents (the normal ComfyUI save format, including subgraphs) can be
  opened. The studio copies them byte-for-byte into its own ComfyUI template
  package and opens them through ComfyUI's native template link. Your original
  files are never modified.
- API graphs are listed but cannot be opened here, because ComfyUI's editor
  expects GUI documents.
- Missing models or LoRAs are shown as hints. The studio never downloads or
  swaps a model; fix them in ComfyUI.
- Optional names, categories and descriptions come from
  config/workflow_registry.json.

Final images should be saved under {workspace}/outputs. SaveImage and
SaveImageAdvanced use ComfyUI's global output folder. Savers with their own
absolute target (for example WAS Image Save) are flagged in the workflow details.
