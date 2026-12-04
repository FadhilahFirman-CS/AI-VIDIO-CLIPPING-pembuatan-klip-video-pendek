export default async function run(page, ui) {
  const before = await ui.snapshot();
  const match = before.match(/@(e\d+) summary/);
  if (!match) return { error: "Pengaturan lanjutan tidak ditemukan", before };
  await ui.click(match[1]);
  await page.waitForTimeout(300);
  await page.screenshot({ path: 'C:\\Users\\Fadhilah Firman\\AppData\\Local\\Temp\\clipper-layout.png', fullPage: true });
  return { snapshot: await ui.snapshot({ full: true }) };
}
