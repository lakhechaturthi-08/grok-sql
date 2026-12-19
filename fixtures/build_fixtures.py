"""Deterministic builder for sample Chinook and Northwind SQLite test fixtures."""

from __future__ import annotations

import contextlib
import sqlite3
from pathlib import Path


def create_chinook_db(db_path: str | Path) -> Path:
    """Create a sample Chinook SQLite database with authentic schema and test data."""
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        path.unlink()

    with contextlib.closing(sqlite3.connect(path)) as conn:
        conn.execute("PRAGMA foreign_keys = ON")
        conn.executescript(
            """
            CREATE TABLE Artist (
                ArtistId INTEGER PRIMARY KEY,
                Name TEXT NOT NULL
            );

            CREATE TABLE Album (
                AlbumId INTEGER PRIMARY KEY,
                Title TEXT NOT NULL,
                ArtistId INTEGER NOT NULL,
                FOREIGN KEY (ArtistId) REFERENCES Artist (ArtistId)
            );

            CREATE TABLE MediaType (
                MediaTypeId INTEGER PRIMARY KEY,
                Name TEXT NOT NULL
            );

            CREATE TABLE Genre (
                GenreId INTEGER PRIMARY KEY,
                Name TEXT NOT NULL
            );

            CREATE TABLE Track (
                TrackId INTEGER PRIMARY KEY,
                Name TEXT NOT NULL,
                AlbumId INTEGER NOT NULL,
                MediaTypeId INTEGER NOT NULL,
                GenreId INTEGER NOT NULL,
                Composer TEXT,
                Milliseconds INTEGER NOT NULL,
                Bytes INTEGER,
                UnitPrice REAL NOT NULL,
                FOREIGN KEY (AlbumId) REFERENCES Album (AlbumId),
                FOREIGN KEY (MediaTypeId) REFERENCES MediaType (MediaTypeId),
                FOREIGN KEY (GenreId) REFERENCES Genre (GenreId)
            );

            CREATE TABLE Employee (
                EmployeeId INTEGER PRIMARY KEY,
                LastName TEXT NOT NULL,
                FirstName TEXT NOT NULL,
                Title TEXT,
                ReportsTo INTEGER,
                BirthDate TEXT,
                HireDate TEXT,
                City TEXT,
                Country TEXT,
                Email TEXT,
                FOREIGN KEY (ReportsTo) REFERENCES Employee (EmployeeId)
            );

            CREATE TABLE Customer (
                CustomerId INTEGER PRIMARY KEY,
                FirstName TEXT NOT NULL,
                LastName TEXT NOT NULL,
                Company TEXT,
                City TEXT,
                State TEXT,
                Country TEXT NOT NULL,
                Email TEXT NOT NULL,
                SupportRepId INTEGER,
                FOREIGN KEY (SupportRepId) REFERENCES Employee (EmployeeId)
            );

            CREATE TABLE Invoice (
                InvoiceId INTEGER PRIMARY KEY,
                CustomerId INTEGER NOT NULL,
                InvoiceDate TEXT NOT NULL,
                BillingCity TEXT,
                BillingCountry TEXT NOT NULL,
                Total REAL NOT NULL,
                FOREIGN KEY (CustomerId) REFERENCES Customer (CustomerId)
            );

            CREATE TABLE InvoiceLine (
                InvoiceLineId INTEGER PRIMARY KEY,
                InvoiceId INTEGER NOT NULL,
                TrackId INTEGER NOT NULL,
                UnitPrice REAL NOT NULL,
                Quantity INTEGER NOT NULL,
                FOREIGN KEY (InvoiceId) REFERENCES Invoice (InvoiceId),
                FOREIGN KEY (TrackId) REFERENCES Track (TrackId)
            );

            CREATE TABLE Playlist (
                PlaylistId INTEGER PRIMARY KEY,
                Name TEXT NOT NULL
            );

            CREATE TABLE PlaylistTrack (
                PlaylistId INTEGER NOT NULL,
                TrackId INTEGER NOT NULL,
                PRIMARY KEY (PlaylistId, TrackId),
                FOREIGN KEY (PlaylistId) REFERENCES Playlist (PlaylistId),
                FOREIGN KEY (TrackId) REFERENCES Track (TrackId)
            );
            """
        )

        conn.executemany(
            "INSERT INTO Artist (ArtistId, Name) VALUES (?, ?)",
            [
                (1, "AC/DC"),
                (2, "Accept"),
                (3, "Aerosmith"),
                (4, "Led Zeppelin"),
                (5, "Queen"),
                (6, "Miles Davis"),
                (7, "Iron Maiden"),
                (8, "Johann Sebastian Bach"),
            ],
        )

        conn.executemany(
            "INSERT INTO Album (AlbumId, Title, ArtistId) VALUES (?, ?, ?)",
            [
                (1, "For Those About To Rock We Salute You", 1),
                (2, "Let There Be Rock", 1),
                (3, "Balls to the Wall", 2),
                (4, "Big Ones", 3),
                (5, "Led Zeppelin IV", 4),
                (6, "Greatest Hits I", 5),
                (7, "Kind of Blue", 6),
                (8, "The Number of the Beast", 7),
                (9, "Brandenburg Concertos", 8),
            ],
        )

        conn.executemany(
            "INSERT INTO MediaType (MediaTypeId, Name) VALUES (?, ?)",
            [
                (1, "MPEG audio file"),
                (2, "Protected AAC audio file"),
                (3, "Purchased AAC audio file"),
            ],
        )

        conn.executemany(
            "INSERT INTO Genre (GenreId, Name) VALUES (?, ?)",
            [
                (1, "Rock"),
                (2, "Jazz"),
                (3, "Metal"),
                (4, "Blues"),
                (5, "Classical"),
            ],
        )

        conn.executemany(
            "INSERT INTO Track (TrackId, Name, AlbumId, MediaTypeId, GenreId, Composer, Milliseconds, Bytes, UnitPrice) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (1, "For Those About To Rock (We Salute You)", 1, 1, 1, "Angus Young, Malcolm Young, Brian Johnson", 343719, 11170334, 0.99),
                (2, "Put The Finger On You", 1, 1, 1, "Angus Young, Malcolm Young, Brian Johnson", 205662, 6713451, 0.99),
                (3, "Let There Be Rock", 2, 1, 1, "AC/DC", 366654, 12021261, 0.99),
                (4, "Whole Lotta Rosie", 2, 1, 1, "AC/DC", 323761, 10547154, 0.99),
                (5, "Balls to the Wall", 3, 2, 3, "Accept", 342562, 5510424, 0.99),
                (6, "Walk On Water", 4, 1, 1, "Steven Tyler, Joe Perry", 295680, 9719579, 0.99),
                (7, "Dream On", 4, 1, 1, "Steven Tyler", 268120, 8821000, 0.99),
                (8, "Black Dog", 5, 1, 1, "Jimmy Page, Robert Plant, John Paul Jones", 296672, 9660588, 0.99),
                (9, "Stairway To Heaven", 5, 1, 1, "Jimmy Page, Robert Plant", 481619, 15706741, 1.99),
                (10, "Bohemian Rhapsody", 6, 1, 1, "Freddie Mercury", 354320, 11520100, 1.99),
                (11, "Another One Bites The Dust", 6, 1, 1, "John Deacon", 214650, 7012300, 0.99),
                (12, "So What", 7, 3, 2, "Miles Davis", 562100, 18200400, 1.29),
                (13, "Freddie Freeloader", 7, 3, 2, "Miles Davis", 589200, 19001200, 1.29),
                (14, "Run to the Hills", 8, 1, 3, "Steve Harris", 233890, 7612900, 0.99),
                (15, "Hallowed Be Thy Name", 8, 1, 3, "Steve Harris", 431200, 14123000, 1.49),
                (16, "Brandenburg Concerto No. 3", 9, 2, 5, "Johann Sebastian Bach", 640500, 10200300, 1.99),
            ],
        )

        conn.executemany(
            "INSERT INTO Employee (EmployeeId, LastName, FirstName, Title, ReportsTo, BirthDate, HireDate, City, Country, Email) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (1, "Adams", "Andrew", "General Manager", None, "1962-02-18", "2020-08-14", "Edmonton", "Canada", "andrew@chinookcorp.com"),
                (2, "Edwards", "Nancy", "Sales Manager", 1, "1958-12-08", "2021-05-01", "Calgary", "Canada", "nancy@chinookcorp.com"),
                (3, "Peacock", "Jane", "Sales Support Agent", 2, "1973-08-29", "2022-04-01", "Calgary", "Canada", "jane@chinookcorp.com"),
                (4, "Park", "Margaret", "Sales Support Agent", 2, "1947-09-19", "2022-05-03", "Calgary", "Canada", "margaret@chinookcorp.com"),
                (5, "Johnson", "Steve", "Sales Support Agent", 2, "1965-03-03", "2023-10-17", "Calgary", "Canada", "steve@chinookcorp.com"),
            ],
        )

        conn.executemany(
            "INSERT INTO Customer (CustomerId, FirstName, LastName, Company, City, State, Country, Email, SupportRepId) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (1, "Luís", "Gonçalves", "Embraer", "São José dos Campos", "SP", "Brazil", "luisg@embraer.com.br", 3),
                (2, "Leonie", "Köhler", None, "Stuttgart", None, "Germany", "leonekohler@surfeu.de", 5),
                (3, "François", "Tremblay", None, "Montréal", "QC", "Canada", "ftremblay@gmail.com", 3),
                (4, "Frank", "Harris", "Google Inc.", "Mountain View", "CA", "USA", "fharris@google.com", 4),
                (5, "Jack", "Smith", "Microsoft Corporation", "Redmond", "WA", "USA", "jacksmith@microsoft.com", 5),
                (6, "Hannah", "Schneider", None, "Berlin", None, "Germany", "hannah.schneider@yahoo.de", 5),
                (7, "Phil", "Hughes", None, "London", None, "United Kingdom", "phil.hughes@gmail.com", 3),
                (8, "Camille", "Bernard", None, "Paris", None, "France", "camille.bernard@yahoo.fr", 4),
            ],
        )

        conn.executemany(
            "INSERT INTO Invoice (InvoiceId, CustomerId, InvoiceDate, BillingCity, BillingCountry, Total) VALUES (?, ?, ?, ?, ?, ?)",
            [
                (1, 2, "2024-01-05", "Stuttgart", "Germany", 2.97),
                (2, 4, "2024-02-14", "Mountain View", "USA", 3.96),
                (3, 1, "2024-03-21", "São José dos Campos", "Brazil", 3.98),
                (4, 5, "2024-04-10", "Redmond", "USA", 5.26),
                (5, 6, "2024-05-19", "Berlin", "Germany", 2.58),
                (6, 3, "2024-06-08", "Montréal", "Canada", 2.97),
                (7, 7, "2024-07-12", "London", "United Kingdom", 3.47),
                (8, 8, "2024-08-25", "Paris", "France", 1.99),
                (9, 4, "2024-09-30", "Mountain View", "USA", 4.96),
                (10, 2, "2024-11-04", "Stuttgart", "Germany", 2.97),
            ],
        )

        conn.executemany(
            "INSERT INTO InvoiceLine (InvoiceLineId, InvoiceId, TrackId, UnitPrice, Quantity) VALUES (?, ?, ?, ?, ?)",
            [
                (1, 1, 1, 0.99, 1),
                (2, 1, 2, 0.99, 2),
                (3, 2, 3, 0.99, 2),
                (4, 2, 9, 1.99, 1),
                (5, 3, 10, 1.99, 2),
                (6, 4, 8, 0.99, 1),
                (7, 4, 12, 1.29, 2),
                (8, 4, 16, 1.99, 1),
                (9, 5, 12, 1.29, 1),
                (10, 5, 13, 1.29, 1),
                (11, 6, 5, 0.99, 3),
                (12, 7, 14, 0.99, 2),
                (13, 7, 15, 1.49, 1),
                (14, 8, 10, 1.99, 1),
                (15, 9, 4, 0.99, 3),
                (16, 9, 9, 1.99, 1),
                (17, 10, 6, 0.99, 1),
                (18, 10, 7, 0.99, 2),
            ],
        )

        conn.executemany(
            "INSERT INTO Playlist (PlaylistId, Name) VALUES (?, ?)",
            [
                (1, "Music"),
                (2, "90's Classic Rock"),
                (3, "Heavy Metal Classics"),
                (4, "Jazz & Classical"),
            ],
        )

        conn.executemany(
            "INSERT INTO PlaylistTrack (PlaylistId, TrackId) VALUES (?, ?)",
            [
                (1, 1), (1, 3), (1, 8), (1, 9), (1, 10), (1, 12), (1, 16),
                (2, 1), (2, 3), (2, 6), (2, 8), (2, 9), (2, 10),
                (3, 5), (3, 14), (3, 15),
                (4, 12), (4, 13), (4, 16),
            ],
        )

        conn.commit()
    return path


def create_northwind_db(db_path: str | Path) -> Path:
    """Create a sample Northwind SQLite database with authentic schema, quoted identifiers, and data."""
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        path.unlink()

    with contextlib.closing(sqlite3.connect(path)) as conn:
        conn.execute("PRAGMA foreign_keys = ON")
        conn.executescript(
            """
            CREATE TABLE Categories (
                CategoryID INTEGER PRIMARY KEY,
                CategoryName TEXT NOT NULL,
                Description TEXT
            );

            CREATE TABLE Suppliers (
                SupplierID INTEGER PRIMARY KEY,
                CompanyName TEXT NOT NULL,
                ContactName TEXT,
                ContactTitle TEXT,
                City TEXT,
                Country TEXT,
                Phone TEXT
            );

            CREATE TABLE Products (
                ProductID INTEGER PRIMARY KEY,
                ProductName TEXT NOT NULL,
                SupplierID INTEGER NOT NULL,
                CategoryID INTEGER NOT NULL,
                QuantityPerUnit TEXT,
                UnitPrice REAL NOT NULL,
                UnitsInStock INTEGER NOT NULL,
                UnitsOnOrder INTEGER NOT NULL,
                ReorderLevel INTEGER NOT NULL,
                Discontinued INTEGER NOT NULL DEFAULT 0,
                FOREIGN KEY (SupplierID) REFERENCES Suppliers (SupplierID),
                FOREIGN KEY (CategoryID) REFERENCES Categories (CategoryID)
            );

            CREATE TABLE Customers (
                CustomerID TEXT PRIMARY KEY,
                CompanyName TEXT NOT NULL,
                ContactName TEXT,
                ContactTitle TEXT,
                City TEXT,
                Region TEXT,
                Country TEXT NOT NULL,
                Phone TEXT
            );

            CREATE TABLE Employees (
                EmployeeID INTEGER PRIMARY KEY,
                LastName TEXT NOT NULL,
                FirstName TEXT NOT NULL,
                Title TEXT,
                City TEXT,
                Country TEXT,
                ReportsTo INTEGER,
                FOREIGN KEY (ReportsTo) REFERENCES Employees (EmployeeID)
            );

            CREATE TABLE Shippers (
                ShipperID INTEGER PRIMARY KEY,
                CompanyName TEXT NOT NULL,
                Phone TEXT
            );

            CREATE TABLE Orders (
                OrderID INTEGER PRIMARY KEY,
                CustomerID TEXT NOT NULL,
                EmployeeID INTEGER NOT NULL,
                OrderDate TEXT NOT NULL,
                RequiredDate TEXT,
                ShippedDate TEXT,
                ShipVia INTEGER NOT NULL,
                Freight REAL NOT NULL,
                ShipName TEXT,
                ShipCity TEXT,
                ShipCountry TEXT NOT NULL,
                FOREIGN KEY (CustomerID) REFERENCES Customers (CustomerID),
                FOREIGN KEY (EmployeeID) REFERENCES Employees (EmployeeID),
                FOREIGN KEY (ShipVia) REFERENCES Shippers (ShipperID)
            );

            CREATE TABLE "Order Details" (
                OrderID INTEGER NOT NULL,
                ProductID INTEGER NOT NULL,
                UnitPrice REAL NOT NULL,
                Quantity INTEGER NOT NULL,
                Discount REAL NOT NULL DEFAULT 0.0,
                PRIMARY KEY (OrderID, ProductID),
                FOREIGN KEY (OrderID) REFERENCES Orders (OrderID),
                FOREIGN KEY (ProductID) REFERENCES Products (ProductID)
            );

            CREATE VIEW ProductSalesSummary AS
            SELECT
                p.ProductID,
                p.ProductName,
                c.CategoryName,
                SUM(od.Quantity) AS TotalUnitsSold,
                ROUND(SUM(od.UnitPrice * od.Quantity * (1.0 - od.Discount)), 2) AS NetRevenue
            FROM Products p
            JOIN Categories c ON c.CategoryID = p.CategoryID
            JOIN "Order Details" od ON od.ProductID = p.ProductID
            GROUP BY p.ProductID, p.ProductName, c.CategoryName;
            """
        )

        conn.executemany(
            "INSERT INTO Categories (CategoryID, CategoryName, Description) VALUES (?, ?, ?)",
            [
                (1, "Beverages", "Soft drinks, coffees, teas, beers, and ales"),
                (2, "Condiments", "Sweet and savory sauces, relishes, spreads, and seasonings"),
                (3, "Confections", "Desserts, candies, and sweet breads"),
                (4, "Dairy Products", "Cheeses"),
                (5, "Seafood", "Seaweed and fish"),
            ],
        )

        conn.executemany(
            "INSERT INTO Suppliers (SupplierID, CompanyName, ContactName, ContactTitle, City, Country, Phone) VALUES (?, ?, ?, ?, ?, ?, ?)",
            [
                (1, "Exotic Liquids", "Charlotte Cooper", "Purchasing Manager", "London", "UK", "(171) 555-2222"),
                (2, "New Orleans Cajun Delights", "Shelley Burke", "Order Administrator", "New Orleans", "USA", "(100) 555-4822"),
                (3, "Tokyo Traders", "Yoshi Nagase", "Marketing Manager", "Tokyo", "Japan", "(03) 3555-5011"),
                (4, "Cooperativa de Quesos 'Las Cabras'", "Antonio del Valle Saavedra", "Export Administrator", "Oviedo", "Spain", "(98) 598 76 54"),
                (5, "Pavlova, Ltd.", "Ian Devling", "Marketing Manager", "Melbourne", "Australia", "(03) 444-2343"),
            ],
        )

        conn.executemany(
            "INSERT INTO Products (ProductID, ProductName, SupplierID, CategoryID, QuantityPerUnit, UnitPrice, UnitsInStock, UnitsOnOrder, ReorderLevel, Discontinued) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (1, "Chai", 1, 1, "10 boxes x 20 bags", 18.00, 39, 0, 10, 0),
                (2, "Chang", 1, 1, "24 - 12 oz bottles", 19.00, 17, 40, 25, 0),
                (3, "Aniseed Syrup", 1, 2, "12 - 550 ml bottles", 10.00, 13, 70, 25, 0),
                (4, "Chef Anton's Cajun Seasoning", 2, 2, "48 - 6 oz jars", 22.00, 53, 0, 0, 0),
                (5, "Chef Anton's Gumbo Mix", 2, 2, "36 boxes", 21.35, 0, 0, 0, 1),
                (6, "Ikura", 3, 5, "12 - 200 ml jars", 31.00, 31, 0, 0, 0),
                (7, "Queso Cabrales", 4, 4, "1 kg pkg.", 21.00, 22, 30, 30, 0),
                (8, "Queso Manchego La Pastora", 4, 4, "10 - 500 g pkgs.", 38.00, 86, 0, 0, 0),
                (9, "Pavlova", 5, 3, "32 - 500 g boxes", 17.45, 29, 0, 10, 0),
                (10, "Alice Mutton", 5, 3, "20 - 1 kg tins", 39.00, 0, 0, 0, 1),
                (11, "Konbu", 3, 5, "2 kg box", 6.00, 24, 0, 5, 0),
                (12, "Carnarvon Tigers", 5, 5, "16 kg pkg.", 62.50, 42, 0, 0, 0),
            ],
        )

        conn.executemany(
            "INSERT INTO Customers (CustomerID, CompanyName, ContactName, ContactTitle, City, Region, Country, Phone) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [
                ("ALFKI", "Alfreds Futterkiste", "Maria Anders", "Sales Representative", "Berlin", None, "Germany", "030-0074321"),
                ("ANATR", "Ana Trujillo Emparedados y helados", "Ana Trujillo", "Owner", "México D.F.", None, "Mexico", "(5) 555-4729"),
                ("BONAP", "Bon app'", "Laurence Lebihan", "Owner", "Marseille", None, "France", "91.24.45.40"),
                ("ERNSH", "Ernst Handel", "Roland Mendel", "Sales Manager", "Graz", None, "Austria", "7675-3425"),
                ("QUICK", "QUICK-Stop", "Horst Kloss", "Accounting Manager", "Cunewalde", None, "Germany", "0372-035188"),
                ("VINET", "Vins et alcools Chevalier", "Paul Henriot", "Accounting Manager", "Reims", None, "France", "26.47.15.10"),
            ],
        )

        conn.executemany(
            "INSERT INTO Employees (EmployeeID, LastName, FirstName, Title, City, Country, ReportsTo) VALUES (?, ?, ?, ?, ?, ?, ?)",
            [
                (1, "Fuller", "Andrew", "Vice President, Sales", "Tacoma", "USA", None),
                (2, "Davolio", "Nancy", "Sales Representative", "Seattle", "USA", 1),
                (3, "Leverling", "Janet", "Sales Representative", "Kirkland", "USA", 1),
                (4, "Peacock", "Margaret", "Sales Representative", "Redmond", "USA", 1),
                (5, "Buchanan", "Steven", "Sales Manager", "London", "UK", 1),
            ],
        )

        conn.executemany(
            "INSERT INTO Shippers (ShipperID, CompanyName, Phone) VALUES (?, ?, ?)",
            [
                (1, "Speedy Express", "(503) 555-9831"),
                (2, "United Package", "(503) 555-3199"),
                (3, "Federal Shipping", "(503) 555-9931"),
            ],
        )

        conn.executemany(
            "INSERT INTO Orders (OrderID, CustomerID, EmployeeID, OrderDate, RequiredDate, ShippedDate, ShipVia, Freight, ShipName, ShipCity, ShipCountry) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (10248, "VINET", 5, "1996-07-04", "1996-08-01", "1996-07-16", 3, 32.38, "Vins et alcools Chevalier", "Reims", "France"),
                (10249, "ALFKI", 2, "1996-07-05", "1996-08-16", "1996-07-10", 1, 11.61, "Alfreds Futterkiste", "Berlin", "Germany"),
                (10250, "ERNSH", 4, "1996-07-08", "1996-08-05", "1996-07-12", 2, 65.83, "Ernst Handel", "Graz", "Austria"),
                (10251, "QUICK", 3, "1996-07-08", "1996-08-05", "1996-07-15", 1, 41.34, "QUICK-Stop", "Cunewalde", "Germany"),
                (10252, "BONAP", 4, "1996-07-09", "1996-08-06", "1996-07-11", 2, 51.30, "Bon app'", "Marseille", "France"),
                (10253, "ERNSH", 2, "1997-01-10", "1997-02-07", "1997-01-16", 2, 58.17, "Ernst Handel", "Graz", "Austria"),
                (10254, "QUICK", 5, "1997-03-11", "1997-04-08", "1997-03-23", 3, 22.98, "QUICK-Stop", "Cunewalde", "Germany"),
                (10255, "ANATR", 3, "1997-05-12", "1997-06-09", "1997-05-15", 3, 148.33, "Ana Trujillo Emparedados", "México D.F.", "Mexico"),
            ],
        )

        conn.executemany(
            'INSERT INTO "Order Details" (OrderID, ProductID, UnitPrice, Quantity, Discount) VALUES (?, ?, ?, ?, ?)',
            [
                (10248, 7, 21.00, 12, 0.0),
                (10248, 11, 6.00, 10, 0.0),
                (10249, 1, 18.00, 15, 0.05),
                (10249, 4, 22.00, 6, 0.0),
                (10250, 12, 62.50, 10, 0.15),
                (10250, 6, 31.00, 20, 0.15),
                (10251, 2, 19.00, 25, 0.05),
                (10251, 9, 17.45, 14, 0.0),
                (10252, 8, 38.00, 30, 0.05),
                (10253, 12, 62.50, 18, 0.0),
                (10253, 7, 21.00, 15, 0.10),
                (10254, 1, 18.00, 40, 0.0),
                (10254, 3, 10.00, 20, 0.0),
                (10255, 9, 17.45, 35, 0.10),
                (10255, 6, 31.00, 10, 0.0),
            ],
        )

        conn.commit()
    return path


def build_all(output_dir: str | Path = Path(__file__).resolve().parent) -> tuple[Path, Path]:
    """Generate both chinook.sqlite and northwind.sqlite in output_dir."""
    out = Path(output_dir)
    chinook = create_chinook_db(out / "chinook.sqlite")
    northwind = create_northwind_db(out / "northwind.sqlite")
    return chinook, northwind


if __name__ == "__main__":
    chinook_path, northwind_path = build_all()
    print(f"Created fixtures:\n  - {chinook_path}\n  - {northwind_path}")
