from core.main_engine import MainEngine

engine = MainEngine("input/Data.csv")

df = engine.run()

print(

    df[

        [

            "Company Domain",

            "MX Status",

            "MX Provider"

        ]

    ].head(10)

)