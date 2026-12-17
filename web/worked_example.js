export function workedExampleMarkup(example) {
  const figure = document.createElement("figure");
  figure.className = "worked-example";
  const caption = document.createElement("figcaption");
  caption.textContent = example.formula;
  const table = document.createElement("table");
  const head = table.createTHead().insertRow();
  for (const label of ["Corner", "Objective value"]) {
    const cell = document.createElement("th");
    cell.scope = "col";
    cell.textContent = label;
    head.append(cell);
  }
  const body = table.createTBody();
  for (const [corner, score] of example.values) {
    const row = body.insertRow();
    const label = document.createElement("th");
    label.scope = "row";
    label.textContent = corner;
    row.append(label);
    row.insertCell().textContent = score;
    if (example.winners.includes(corner)) row.className = "worked-example-result";
  }
  const result = document.createElement("p");
  result.className = "worked-example-result";
  result.textContent = "Highest among the listed corners · " + example.winners.join(", ");
  figure.append(caption, table, result);
  return figure;
}
