# Europese ticketprijzen

Dit dashboard vergelijkt een logistische S-curve met een Random Forest voor Europese enkele economyreizen. Kies eerst een vertrekluchthaven en vervolgens een beschikbare bestemming. De zijbalk bevat ook filters voor vliegtuigcategorie, seizoen, vertrekdag, dagdeel, vluchtduur en maatschappij. Dezelfde selectie geldt voor alle tabbladen.

## Starten in PowerShell

Voer vanuit de map `cm/dashboard` het volgende uit. De eerste twee opdrachten zijn alleen nodig voor een nieuwe installatie.

```powershell
uv venv --python 3.12
uv pip install --python .\.venv\Scripts\python.exe -r requirements.txt
.\.venv\Scripts\python.exe -m streamlit run app.py --server.address=127.0.0.1
```

Lokaal gebruikt het dashboard de CSV in `../data`. De GitHub-versie kan de gecomprimeerde CSV in `data/Europese_ticketprijzen.csv.gz` gebruiken. Na een wijziging van de gegevens kun je de Grid Search, validatie en eindtest opnieuw uitvoeren. Dit duurt enkele minuten. Het rapport bevat een checksum, zodat het dashboard cijfers voor de juiste versie toont.

```powershell
.\.venv\Scripts\python.exe ticket_models.py
```

## Interpretatie

- **S-curve** en **Random Forest** tonen elk de verwachte prijs voor het gekozen vluchtprofiel. Met **Dagen vóór vertrek** selecteer je het boekingsmoment voor de prijskaarten en de markering in de grafiek. Onder de grafiek kun je de dagwaarden als CSV downloaden.
- **Vergelijking** toont beide voorspellingen en de belangrijkste modelparameters. De toetsresultaten tonen ook de fouten voor het boekingsvenster bij het geselecteerde aantal dagen. De afstemming gebruikt vijf vouwen op de trainingsset, gegroepeerd per vlucht. De selectie van extra variabelen gebruikt een aparte chronologische validatieset, gevolgd door de eindtest.

De prijzen zijn gemeten aanbiedingen. De CSV bevat geen verkoopaantallen, dus het dashboard schat geen vraag of prijselasticiteit.

## Streamlit Community Cloud

Pak het publicatiepakket uit in de hoofdmap van het GitHub-repository. Kies op [Streamlit Community Cloud](https://share.streamlit.io/) **Create app**, selecteer dat repository en de branch met het pakket en stel **Main file path** in op `app.py`. Kies Python **3.12** onder **Advanced settings**. Na de eerste start staat de app op een `streamlit.app`-adres. Via **Share** bepaal je wie het adres kan openen.
