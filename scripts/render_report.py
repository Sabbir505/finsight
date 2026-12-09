import pymupdf

doc = pymupdf.open("data/reports/investigation_2.pdf")
print(len(doc), "pages")
for i in range(min(2, len(doc))):
    pix = doc[i].get_pixmap(dpi=110)
    out = f"data/e2e_shots/report_page_{i + 1}.png"
    pix.save(out)
    print("saved", out)
    print(doc[i].get_text()[:300].replace("\n", " | "))
doc.close()
