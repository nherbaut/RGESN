#!/usr/bin/env python3

import argparse
import re
from collections import Counter
from functools import lru_cache
from pathlib import Path
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup
from flask import Flask, redirect, render_template_string, url_for


RGESN_URL = (
    "https://ecoresponsable.numerique.gouv.fr/"
    "publications/referentiel-general-ecoconception/"
)

CRITERION_RE = re.compile(
    r"^\s*(\d+\.\d+)\s*[–—-]\s*(.+?)\s*$",
    re.DOTALL,
)

CONTENT_FIELDS = (
    "Objectif",
    "Mise en œuvre",
    "Moyen de test ou de contrôle",
)

DROPBOX_FREQUENCY_THRESHOLD = 5
MULTI_VALUE_COLUMN = "Métiers"

app = Flask(__name__)


def text(element):
    """Texte normalisé d'un élément HTML."""
    return re.sub(
        r"\s+",
        " ",
        element.get_text(" ", strip=True),
    ).strip()


def criterion_container(h3):
    """
    Trouve le conteneur HTML correspondant à un seul critère.

    Le code évite de dépendre d'une classe CSS particulière du site.
    """
    for parent in h3.parents:
        if parent.name == "main":
            break

        if parent.name not in {"li", "section", "article", "div"}:
            continue

        criterion_headers = [
            candidate
            for candidate in parent.find_all("h3")
            if CRITERION_RE.match(text(candidate))
        ]

        if (
            len(criterion_headers) == 1
            and parent.find("table") is not None
            and "Objectif" in parent.get_text()
        ):
            return parent

    return h3.parent


def parse_metadata(container):
    """
    Extrait dynamiquement les colonnes du tableau :
    Difficulté, Priorité, Cible, Métiers, etc.
    """
    table = container.find("table")
    if table is None:
        return {}

    rows = table.find_all("tr")

    for i, row in enumerate(rows):
        headers = row.find_all("th")
        if not headers:
            continue

        names = [text(header) for header in headers]

        for value_row in rows[i + 1:]:
            cells = value_row.find_all("td")
            if cells:
                values = [text(cell) for cell in cells]
                return dict(zip(names, values))

    return {}


def parse_content_sections(container):
    """
    Extrait les paragraphes HTML des sections de contenu. Conserver le markup
    permet notamment de préserver la séparation des paragraphes dans le
    tableau rendu.
    """
    paragraphs = {label: [] for label in CONTENT_FIELDS}
    active_section = None

    for element in container.find_all(True):
        label = text(element)

        if label in CONTENT_FIELDS:
            active_section = label
            continue

        if label == "Permalien":
            active_section = None
            continue

        if element.name == "p" and active_section:
            paragraphs[active_section].append(str(element))

    return {
        label: "\n".join(paragraphs[label])
        for label in CONTENT_FIELDS
    }


@lru_cache(maxsize=1)
def load_rgesn():
    response = requests.get(
        RGESN_URL,
        timeout=30,
        headers={
            "User-Agent": (
                "Mozilla/5.0 RGESN-table/1.0 "
                "(educational/research use)"
            )
        },
    )
    response.raise_for_status()

    soup = BeautifulSoup(response.text, "html.parser")

    rows = []
    metadata_columns = []

    for h3 in soup.find_all("h3"):
        match = CRITERION_RE.match(text(h3))

        if not match:
            continue

        number = match.group(1)
        question = match.group(2)

        # La thématique correspond au h2 précédent.
        h2 = h3.find_previous("h2")
        theme = text(h2) if h2 else ""

        container = criterion_container(h3)

        metadata = parse_metadata(container)
        sections = parse_content_sections(container)

        # Conserver l'ordre d'apparition des métadonnées.
        for column in metadata:
            if column not in metadata_columns:
                metadata_columns.append(column)

        permalink = ""

        for link in container.find_all("a", href=True):
            if text(link) == "Permalien":
                permalink = urljoin(RGESN_URL, link["href"])
                break

        major, minor = map(int, number.split("."))

        row = {
            "Thématique": theme,
            "Numéro": number,
            "Critère": question,
            **metadata,
            **sections,
            "Permalien": permalink,

            # Valeur interne utilisée pour trier 1.2 avant 1.10.
            "_order": major * 1000 + minor,
        }

        rows.append(row)

    if not rows:
        raise RuntimeError(
            "Aucun critère RGESN détecté. "
            "La structure HTML du site a peut-être changé."
        )

    columns = [
        "Thématique",
        "Numéro",
        "Critère",
        *metadata_columns,
        *CONTENT_FIELDS,
        "Permalien",
    ]

    # Toutes les lignes possèdent toutes les colonnes.
    for row in rows:
        for column in columns:
            row.setdefault(column, "")

    return columns, rows


PAGE = """
<!doctype html>
<html lang="fr">
<head>
    <meta charset="utf-8">
    <meta
        name="viewport"
        content="width=device-width, initial-scale=1"
    >

    <title>RGESN</title>

    <link
        href="https://cdn.jsdelivr.net/npm/bootstrap@5.3.8/dist/css/bootstrap.min.css"
        rel="stylesheet"
    >

    <link
        href="https://cdn.datatables.net/2.3.6/css/dataTables.bootstrap5.min.css"
        rel="stylesheet"
    >

    <style>
        body {
            padding: 2rem;
        }

        #rgesn th {
            vertical-align: top;
            min-width: 10rem;
        }

        #rgesn td {
            vertical-align: top;
        }

        #rgesn th:nth-child(4),
        #rgesn td:nth-child(4) {
            min-width: 28rem;
        }

        .selection-column {
            min-width: 6rem !important;
            text-align: center;
        }

        .column-filter {
            margin-top: .4rem;
            min-width: 8rem;
            font-weight: normal;
        }

        .filter-dropdown {
            position: relative;
        }

        .filter-dropdown summary {
            cursor: pointer;
            list-style: none;
        }

        .filter-dropdown summary::-webkit-details-marker {
            display: none;
        }

        .filter-dropdown-menu {
            position: fixed;
            z-index: 1050;
            width: max-content;
            min-width: 14rem;
            max-width: 24rem;
            max-height: 20rem;
            overflow-y: auto;
            padding: .5rem;
            background: var(--bs-body-bg);
            border: 1px solid var(--bs-border-color);
            border-radius: var(--bs-border-radius);
            box-shadow: var(--bs-box-shadow);
        }

        .filter-dropdown-menu label {
            display: block;
            margin: .25rem 0;
            white-space: normal;
        }

        .long-text {
            white-space: pre-wrap;
            min-width: 25rem;
            max-width: 45rem;
        }

        details summary {
            cursor: pointer;
            white-space: nowrap;
        }
    </style>
</head>

<body>

<div class="container-fluid">

    <div class="d-flex justify-content-between align-items-center mb-4">
        <div>
            <h1>Référentiel RGESN</h1>
            <p class="text-secondary mb-0">
                {{ rows|length }} critères chargés depuis
                <a href="{{ rgesn_url }}" target="_blank" rel="noopener">
                    la source officielle
                </a>.
            </p>
        </div>

        {% if not static_output %}
            <form method="post" action="{{ url_for('refresh') }}">
                <button class="btn btn-outline-primary">
                    Actualiser les données
                </button>
            </form>
        {% endif %}

        <button
            id="generate-docx"
            class="btn btn-primary ms-auto"
            type="button"
            disabled
        >
            Générer le document Word
        </button>
    </div>

    <div class="table-responsive">
        <table
            id="rgesn"
            class="table table-striped table-hover table-bordered"
        >
            <thead>
                <tr>
                    <th data-dt-order="disable" class="selection-column">
                        Sélection
                    </th>
                {% for column in columns %}
                    <th>
                        <div>{{ column }}</div>

                        {% if column in filter_options %}
                            <details
                                class="filter-dropdown column-filter"
                                data-column="{{ loop.index }}"
                                data-match="{{ 'contains' if column == multi_value_column else 'exact' }}"
                            >
                                <summary
                                    class="form-select form-select-sm"
                                    aria-label="Filtrer {{ column }}"
                                >
                                    Filtrer
                                </summary>
                                <div class="filter-dropdown-menu">
                                    <label>
                                        <input
                                            type="checkbox"
                                            class="filter-all"
                                            checked
                                        >
                                        Tous
                                    </label>
                                    <label>
                                        <input
                                            type="checkbox"
                                            class="filter-none"
                                        >
                                        Aucun
                                    </label>
                                    <hr class="my-2">
                                    {% for value in filter_options[column] %}
                                        <label>
                                            <input
                                                type="checkbox"
                                                class="filter-value"
                                                value="{{ value }}"
                                                checked
                                            >
                                            {{ value }}
                                        </label>
                                    {% endfor %}
                                </div>
                            </details>
                        {% else %}
                            <input
                                type="search"
                                class="form-control form-control-sm column-filter"
                                data-column="{{ loop.index }}"
                                placeholder="Filtrer"
                                aria-label="Filtrer {{ column }}"
                            >
                        {% endif %}
                    </th>
                {% endfor %}
                </tr>
            </thead>

            <tbody>
            {% for row in rows %}
                <tr
                    data-criterion-id="{{ row['Numéro'] }}"
                    data-theme="{{ row['Thématique'] }}"
                    data-criterion="{{ row['Critère'] }}"
                >
                    <td class="selection-column">
                        <input
                            type="checkbox"
                            class="form-check-input row-selector"
                            aria-label="Sélectionner le critère {{ row['Numéro'] }}"
                        >
                    </td>
                {% for column in columns %}

                    {% if column == "Numéro" %}
                        <td
                            data-order="{{ row['_order'] }}"
                            data-search="{{ row[column] }}"
                        >
                            {{ row[column] }}
                        </td>

                    {% elif column == "Permalien" %}
                        <td data-search="{{ row[column] }}">
                            {% if row[column] %}
                                <a
                                    href="{{ row[column] }}"
                                    target="_blank"
                                    rel="noopener"
                                >
                                    ouvrir
                                </a>
                            {% endif %}
                        </td>

                    {% elif column in long_columns %}
                        <td data-search="{{ row[column]|striptags }}">
                            {% if row[column] %}
                                <details>
                                    <summary>Afficher</summary>
                                    <div class="long-text mt-2">
                                        {{ row[column]|safe }}
                                    </div>
                                </details>
                            {% endif %}
                        </td>

                    {% else %}
                        <td data-search="{{ row[column] }}">
                            {{ row[column] }}
                        </td>
                    {% endif %}

                {% endfor %}
                </tr>
            {% endfor %}
            </tbody>

        </table>
    </div>
</div>

<script
    src="https://code.jquery.com/jquery-3.7.1.min.js">
</script>

<script
    src="https://cdn.datatables.net/2.3.6/js/dataTables.min.js">
</script>

<script
    src="https://cdn.datatables.net/2.3.6/js/dataTables.bootstrap5.min.js">
</script>

<script
    src="https://unpkg.com/docx@9.5.1/dist/index.umd.cjs">
</script>

<script>
const table = new DataTable("#rgesn", {
    paging: false,

    order: [[2, "asc"]],

    layout: {
        topStart: null,
        topEnd: "search",
        bottomStart: "info",
        bottomEnd: null
    },

    language: {
        search: "Recherche globale :",
        lengthMenu: "_MENU_ lignes par page",
        info: "_START_ à _END_ sur _TOTAL_ critères",
        infoEmpty: "Aucun critère",
        zeroRecords: "Aucun critère correspondant",
        emptyTable: "Aucune donnée",
        paginate: {
            first: "Premier",
            last: "Dernier",
            next: "Suivant",
            previous: "Précédent"
        }
    }
});

const escapeRegex = value => [...value].map(character =>
    "^$.*+?()[]{}|".includes(character)
        ? String.fromCharCode(92) + character
        : character
).join("");


/*
 * Un filtre indépendant pour chaque colonne. Les menus déroulants permettent
 * de cocher plusieurs valeurs exactes ; les champs texte gardent la recherche
 * partielle de DataTables.
 */
const initializedFilters = new WeakSet();

const initializeFilter = input => {
    if (initializedFilters.has(input)) {
        return;
    }

    initializedFilters.add(input);

    /*
     * Empêche un clic dans le champ de déclencher le tri
     * de la colonne.
     */
    for (const eventName of ["click", "mousedown"]) {
        input.addEventListener(eventName, event => {
            event.stopPropagation();
        });
    }

    if (input.classList.contains("filter-dropdown")) {
        const choices = [...input.querySelectorAll(".filter-value")];
        const all = input.querySelector(".filter-all");
        const none = input.querySelector(".filter-none");
        const column = Number(input.dataset.column);
        const matchMode = input.dataset.match;
        const menu = input.querySelector(".filter-dropdown-menu");

        const positionMenu = () => {
            const summary = input.querySelector("summary");
            const bounds = summary.getBoundingClientRect();

            menu.style.left = `${bounds.left}px`;
            menu.style.top = `${bounds.bottom + 4}px`;
        };

        input.addEventListener("toggle", () => {
            if (input.open) {
                positionMenu();
            }
        });

        window.addEventListener("resize", () => {
            if (input.open) {
                positionMenu();
            }
        });

        const applyFilter = () => {
            const selected = choices
                .filter(choice => choice.checked)
                .map(choice => escapeRegex(choice.value));
            const everyValueIsSelected = selected.length === choices.length;
            const noValueIsSelected = selected.length === 0;
            const searchExpression = selected.length === 0
                ? "(?!)"
                : matchMode === "contains"
                    ? `(?:${selected.join("|")})`
                    : `^(?:${selected.join("|")})$`;

            all.checked = everyValueIsSelected;
            all.indeterminate = !noValueIsSelected && !everyValueIsSelected;
            none.checked = noValueIsSelected;

            table
                .column(column)
                .search(
                    everyValueIsSelected ? "" : searchExpression,
                    { regex: true, smart: false }
                )
                .draw();
        };

        all.addEventListener("change", () => {
            choices.forEach(choice => {
                choice.checked = all.checked;
            });
            applyFilter();
        });

        none.addEventListener("change", () => {
            choices.forEach(choice => {
                choice.checked = !none.checked;
            });
            applyFilter();
        });

        choices.forEach(choice => {
            choice.addEventListener("change", applyFilter);
        });
    } else {
        input.addEventListener("input", () => {
            const column = Number(input.dataset.column);

            table
                .column(column)
                .search(input.value)
                .draw();
        });
    }
};

const initializeFilters = () => {
    document.querySelectorAll(".column-filter").forEach(initializeFilter);
};

initializeFilters();
table.on("draw", initializeFilters);

const documentButton = document.querySelector("#generate-docx");

const selectedRows = () => [
    ...document.querySelectorAll(".row-selector:checked")
].map(checkbox => checkbox.closest("tr"));

const updateDocumentButton = () => {
    const count = selectedRows().length;

    documentButton.disabled = count === 0;
    documentButton.textContent = count === 0
        ? "Générer le document Word"
        : `Générer le document Word (${count})`;
};

document.addEventListener("change", event => {
    if (event.target.classList.contains("row-selector")) {
        updateDocumentButton();
    }
});

const tableBorders = {
    top: { style: docx.BorderStyle.SINGLE, size: 6, color: "000000" },
    bottom: { style: docx.BorderStyle.SINGLE, size: 6, color: "000000" },
    left: { style: docx.BorderStyle.SINGLE, size: 6, color: "000000" },
    right: { style: docx.BorderStyle.SINGLE, size: 6, color: "000000" },
    insideHorizontal: { style: docx.BorderStyle.SINGLE, size: 6, color: "000000" },
    insideVertical: { style: docx.BorderStyle.SINGLE, size: 6, color: "000000" }
};

const labelCell = label => new docx.TableCell({
    children: [
        new docx.Paragraph({
            children: [new docx.TextRun({ text: label, bold: true })]
        })
    ]
});

const textCell = value => new docx.TableCell({
    children: [new docx.Paragraph({ text: value })]
});

const criterionBlock = row => new docx.Table({
    width: { size: 100, type: docx.WidthType.PERCENTAGE },
    borders: tableBorders,
    rows: [
        new docx.TableRow({
            children: [labelCell("ID"), textCell(row.dataset.criterionId)]
        }),
        new docx.TableRow({
            children: [labelCell("Thématique"), textCell(row.dataset.theme)]
        }),
        new docx.TableRow({
            children: [labelCell("Libellé du critère"), textCell(row.dataset.criterion)]
        }),
        new docx.TableRow({
            children: [
                labelCell("Évaluation"),
                new docx.TableCell({
                    children: [
                        new docx.Paragraph({
                            children: [
                                new docx.CheckBox({
                                    checked: false,
                                    alias: "Conforme"
                                }),
                                new docx.TextRun(" Conforme    "),
                                new docx.CheckBox({
                                    checked: false,
                                    alias: "Non conforme"
                                }),
                                new docx.TextRun(" Non conforme    "),
                                new docx.CheckBox({
                                    checked: false,
                                    alias: "Non applicable"
                                }),
                                new docx.TextRun(" Non applicable")
                            ]
                        })
                    ]
                })
            ]
        }),
        new docx.TableRow({
            children: [
                labelCell("Commentaire"),
                new docx.TableCell({
                    children: [
                        new docx.Paragraph(""),
                        new docx.Paragraph(""),
                        new docx.Paragraph("")
                    ]
                })
            ]
        })
    ]
});

const teamBlock = new docx.Table({
    width: { size: 100, type: docx.WidthType.PERCENTAGE },
    borders: tableBorders,
    rows: [
        new docx.TableRow({
            children: [
                new docx.TableCell({
                    children: [
                        new docx.Paragraph({
                            children: [
                                new docx.TextRun({
                                    text: "Membres de l’équipe rédactrice",
                                    bold: true
                                })
                            ]
                        }),
                        new docx.Paragraph(""),
                        new docx.Paragraph(""),
                        new docx.Paragraph(""),
                        new docx.Paragraph(""),
                        new docx.Paragraph(""),
                        new docx.Paragraph("")
                    ]
                })
            ]
        })
    ]
});

documentButton.addEventListener("click", async () => {
    const rows = selectedRows();

    if (rows.length === 0) {
        return;
    }

    if (!window.docx) {
        window.alert("La bibliothèque de génération Word n’a pas été chargée.");
        return;
    }

    documentButton.disabled = true;
    documentButton.textContent = "Génération du document…";

    const children = [
        new docx.Paragraph({
            text: "Grille d’évaluation RGESN",
            heading: docx.HeadingLevel.TITLE
        }),
        new docx.Paragraph({ text: `Critères sélectionnés : ${rows.length}` }),
        new docx.Paragraph({ text: "" }),
        teamBlock,
        new docx.Paragraph({ children: [new docx.PageBreak()] })
    ];

    rows.forEach((row, index) => {
        children.push(new docx.Paragraph({ text: "" }));
        children.push(criterionBlock(row));

        if (index < rows.length - 1) {
            children.push(new docx.Paragraph({ text: "" }));
        }
    });

    const documentFile = new docx.Document({
        sections: [{ children }]
    });
    const blob = await docx.Packer.toBlob(documentFile);
    const link = document.createElement("a");
    const url = URL.createObjectURL(blob);

    link.href = url;
    link.download = "grille-evaluation-rgesn.docx";
    link.click();
    URL.revokeObjectURL(url);
    updateDocumentButton();
});

document.addEventListener("click", event => {
    document.querySelectorAll(".filter-dropdown[open]").forEach(dropdown => {
        if (!dropdown.contains(event.target)) {
            dropdown.open = false;
        }
    });
}, true);
</script>

</body>
</html>
"""


@app.get("/")
def index():
    columns, rows = load_rgesn()
    return render_page(columns, rows)


def render_page(columns, rows, static_output=False):
    filter_options = {}

    for column in columns:
        if column == MULTI_VALUE_COLUMN:
            # Chaque cellule contient une liste séparée par des virgules. Les
            # métiers proposés sont l'union dédupliquée de toutes ces listes.
            values = [
                value.strip()
                for row in rows
                for value in row[column].split(",")
                if value.strip()
            ]
        else:
            values = [row[column] for row in rows if row[column]]

        frequencies = Counter(values)

        # Une seule valeur fréquente suffit : la dropbox doit néanmoins
        # proposer toutes les valeurs renseignées de la colonne.
        if any(
            frequency > DROPBOX_FREQUENCY_THRESHOLD
            for frequency in frequencies.values()
        ):
            filter_options[column] = sorted(frequencies)

    return render_template_string(
        PAGE,
        columns=columns,
        rows=rows,
        rgesn_url=RGESN_URL,
        long_columns=set(CONTENT_FIELDS),
        filter_options=filter_options,
        multi_value_column=MULTI_VALUE_COLUMN,
        static_output=static_output,
    )


@app.post("/refresh")
def refresh():
    load_rgesn.cache_clear()
    return redirect(url_for("index"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Affiche ou exporte le référentiel RGESN."
    )
    parser.add_argument(
        "--output",
        type=Path,
        metavar="FICHIER.html",
        help="Génère une page HTML statique à cet emplacement.",
    )
    args = parser.parse_args()

    if args.output:
        columns, rows = load_rgesn()
        with app.app_context():
            page = render_page(columns, rows, static_output=True)

        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(page, encoding="utf-8")
        print(f"Page statique générée : {args.output}")
    else:
        app.run(
            host="127.0.0.1",
            port=5000,
            debug=True,
        )
