import os

from mof_rag.cache.cache import PaperCache
from mof_rag.extractors.paper_extractor import PaperExtractor
from mof_rag.config.settings import Settings, ExtractorSettings
from mof_rag.processors.section_processor import SectionProcessor
from mof_rag.extractors.chemical_extractor import SynthesisLinker


class PaperPipeline:

    def __init__(self,
                 settings: Settings,
                 extractor_settings: ExtractorSettings
    ):


        self.settings = settings

        self.extractor_settings = extractor_settings

        self.paper_cache = PaperCache(
            cache_dir = self.settings.marker_cache_dir
        )

        self.paper_extractor = PaperExtractor(
            settings= self.extractor_settings
        )



    def run(self):
        # Test on one file for simplicity first
        INPUT_FILE = "/Users/jamesgodfrey/Documents/Code/knowledgegraphRAG_Setup/downloads/10.1002_anie.201204475.pdf" # "experimental section"
        #INPUT_FILE = "/Users/jamesgodfrey/Documents/Code/knowledgegraphRAG_Setup/downloads/10.1002_chem.202005474.pdf" # "experimental section"

        # Get cache or extract document

        cache = self.paper_cache.get_cache(input_file=INPUT_FILE)

        if cache is None:

            print("No cached file found: "
                  f"{self.paper_cache.get_filename(INPUT_FILE)}"
            )


            blocks, document = self.paper_extractor.extract(
                pdf_path= INPUT_FILE
            )

            # Now save the extracted to cache
            self.paper_cache.save_cache(
                document=document,
                input_file= INPUT_FILE
            )

        else:

            print(f"Found cached file:"
                  f"{self.paper_cache.get_filename(INPUT_FILE)}"
            )

            blocks, document = cache



        # Process sections

        section_processor = SectionProcessor(
            blocks= blocks,
            document= document
        )

        results = section_processor.extract()


        return results






if __name__ == "__main__":

    settings = Settings()
    extractor_settings = ExtractorSettings()

    paper_pipeline = PaperPipeline(
        settings=settings,
        extractor_settings=extractor_settings
    )
    res = paper_pipeline.run()

    print("RESULTS::\n")

    print(res.keys())
    print()

    for section in res.get("sections", []):
        print("PARNET")
        print(section.get("parent"))
        print("HEADING::")
        print(section.get("heading"))
        print("\n")



    # Experimental section identifier here.
    # simple classifier?
    experimental = [
    section
    for section in res.get("sections", [])
    if (section.get("parent") or "").strip().lower() == "experimental section"
    ]
    print(experimental)



    synthesis_linker = SynthesisLinker()
    synthesis_results = []

    for section in experimental:
        for paragraph in section.get("paragraphs") or []:
            linked = synthesis_linker.run(text=paragraph["text"])

            # Keep provenance so each result can be traced back to the paper
            synthesis_results.append({
                "idx": paragraph["idx"],
                "page": paragraph["page"],
                "result": linked,
            })

    print("FINISHED PIPELINE")





