# demand_to_deal

Discovering latent markets by matching field demand with technological capabilities

## Modules
| Folder | Description | Status |
|---|---|---|
| [service/](service/) | Web API skeleton (FastAPI, calls RFPLens) | Skeleton |
| [g2b-radar-server/](g2b-radar-server/) | **B2G Radar** — search server and Chrome extension for KONEPS service tenders that searches attachment text as well (on-demand collection, team server, webhook receiver) | In operation |
| &nbsp;&nbsp;&nbsp;└ [rfplens/](g2b-radar-server/rfplens/) | **RFPLens** — RFP document reading and structuring engine inside B2G Radar (full-corpus reading, section labels, requirement units) | v0.1.0 |
| [capability/](capability/) | Supply-side company capability cards (TOML) and notice fit check — Go / consortium / No-Go, with a Claude skill for interpretation | Prototype |
| matching/ | Demand–technology matching and validation | Planned |


