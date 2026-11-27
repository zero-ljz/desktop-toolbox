async function pair(value) {
  const button = document.querySelector("button");
  button.disabled = true;
  try {
    const response = await fetch("pair", { method: "POST", body: value });
    if (!response.ok) throw new Error((await response.json()).error || "配对失败。");
    location.replace("/app/");
  } catch (error) {
    document.getElementById("pair-error").textContent = error.message;
    button.disabled = false;
  }
}
document.getElementById("pair-form").onsubmit = event => {
  event.preventDefault();
  pair(document.getElementById("pair-code").value.trim());
};
if (location.hash.length > 1) {
  const ticket = location.hash.slice(1);
  history.replaceState(null, "", location.pathname);
  pair(ticket);
}
