import logging
import re

import unicodeit
from bs4 import BeautifulSoup
from marker.schema import BlockTypes
from pylatexenc.latex2text import LatexNodes2Text



class SectionProcessor:

    def __init__ (self, blocks, document):
        self.blocks = blocks
        self.document = document

        self.latex_converter = LatexNodes2Text()



    def process_blocks(self):

        sections = []
        captions = []
        tables = []

        current_section = {
            "heading": "Preamble",
            "heading_idx": None,
            "paragraphs": []
        }
        sections.append(current_section)

        for idx, block in enumerate(self.blocks):

            # Ignore PageHeader and PageFooter
            if block.block_type in (BlockTypes.PageHeader, BlockTypes.PageFooter):
                logging.debug(f"REMOVING HEADER / FOOTER, {block}\n")
                continue


            elif block.block_type == BlockTypes.SectionHeader:
                heading = block.raw_text(self.document).strip()

                if not heading:
                    logging.debug("Empty heading, continuing current section")
                    continue

                current_section = {
                    "heading": heading,
                    "heading_idx": idx,
                    "paragraphs": []
                }
                sections.append(current_section)
        
        
            elif block.block_type == BlockTypes.Table:
                tables.append(
                    {
                        "text" : block.raw_text(self.document),
                        "idx" : idx,
                        "page" : block.page_id
                    }
                )

            elif block.block_type == BlockTypes.Caption:
                captions.append(
                        {
                            "text" : block.raw_text(self.document),
                            "idx" : idx,
                            "page" : block.page_id
                        }
                    )


            elif block.block_type == BlockTypes.Text:
                text = block.raw_text(self.document)
                if text and text.strip():
                    cleaned_text = text.strip()
                    current_section["paragraphs"].append(
                        {
                            "text" : cleaned_text,
                            "idx": idx,
                            "page": block.page_id
                        }
                    )


            else:
                logging.debug(f"UNHANDLED {block.block_type} at idx {idx}")
        
        return {
            "sections": sections,
            "captions": captions,
            "tables": tables
        }



    @staticmethod
    def strip_html(text):

        soup = BeautifulSoup(text, 'html.parser')

        return soup.get_text(separator=" ")



    @staticmethod
    def is_table_caption(caption):

        if caption.lower().startswith("table"):
            logging.debug(f"Table Caption {caption}")
            return True

        
        elif re.search(pattern=r"table \d+", string=caption, flags=re.IGNORECASE):
            logging.debug(f"Table Caption {caption}")
            return True

        else:
            logging.debug(f"Figure Caption {caption}")
            return False



    def convert_latex(self, text):            
        return self.latex_converter.latex_to_text(text)



    def convert_unicode(self, text):
        text = unicodeit.replace(text)
        text = text.replace("\u2212", "-")

        return text




    @staticmethod
    def identify_references(text):

        # Match reference numbering formats:
        reference_start_pattern = re.compile(
            r"^\s*(?:\[\d+\]|\d+[.)]?)(?=\s)"
        )

        # Match publication years from 1900–2099
        year_pattern = re.compile(r"\b(?:19|20)\d{2}\b")

        # Match references marked as unpublished
        unpublished_pattern = re.compile(
            r"\bunpublished\b", re.IGNORECASE
        )

        has_number = bool(
            reference_start_pattern.match(text)
        )

        has_year = bool(
            year_pattern.search(text)
        )

        is_unpublished = bool(
            unpublished_pattern.search(text)
        )

        # Check for capitalised author names or initials
        has_capitals = bool(
            re.search(r"\b[A-Z][a-z]+|\b[A-Z]\.", text)
        )


        # Require numbering and either a year or unpublished marker.
        # Capitalisation is an additional supporting feature.
        if (
            has_number
            and (has_year or is_unpublished)
            and has_capitals
        ):
            logging.debug(f"Reference detected")
            return True

        else:
            return False




    @staticmethod
    def remove_heading_words(text):

        if not text or not text.strip():
            return ""

        header_removal_words = [
            "view article online",
            "published on",
            "downloaded by",
            "http://",
            "https://"
        ]

        sentences = re.split(r'(?<=[.!?])\s+', text)

        cleaned_sentences = []

        for sentence in sentences:

            sentence_lower = sentence.lower()

            if any(word in sentence_lower for word in header_removal_words):
                logging.debug(f"Removing boilerplate sentence:\n{sentence}")

            else:
                cleaned_sentences.append(sentence)

        reconstructed = " ".join(cleaned_sentences).strip()

        return reconstructed if reconstructed else ""




    def concat_span_data_types(self, blocks):

        groups = []
        current_group = []

        for idx, block in enumerate(blocks):

            # Any block other than Span / ListItem / Line ends the current run
            if block.block_type not in (BlockTypes.Span, BlockTypes.ListItem, BlockTypes.Line):
                if current_group:
                    groups.append(current_group)
                current_group = []

            elif block.block_type == BlockTypes.Span:
                current_group.append({
                    "text": block.raw_text(self.document),
                    "idx": idx,
                    "page": block.page_id
                })

        # Don't lose the final run
        if current_group:
            groups.append(current_group)

        # Each group of spans becomes one record
        doc_spans = []
        for group in groups:
            text = " ".join(span["text"] for span in group)
            text = re.sub(r"\s+", " ", text).strip()

            if text:
                doc_spans.append({
                    "text": text,
                    "idx": [span["idx"] for span in group],
                    "pages": sorted({span["page"] for span in group})
                })

        return doc_spans


    @staticmethod
    def escape_percentage(text):

        return re.sub(r"(?<!\\)%", r"\\%", text)



    def clean_text(self, text):

        text = self.strip_html(text= text)
        text = self.convert_unicode(text= text)
        text = self.escape_percentage(text= text)
        text = self.convert_latex(text= text)
        text = re.sub(r"-\s*\n\s*", "-", text)
        text = re.sub(r"\s+", " ", text).strip()

        return text




    
    def extract(self):

        # Initial split of blocks. Useful to use html for separating into paragraphs, hence before the html clean.
        results = self.process_blocks()
        references = []

        # Main text block
        sections= results.get("sections")
        for section in sections:

            kept_paragraphs= []

            for text_dict in section.get('paragraphs'):
                text = text_dict.get("text")

                text = self.clean_text(text= text)
                text_dict['text'] = text

                if self.identify_references(text= text):
                    references.append(text_dict)
                else:
                    kept_paragraphs.append(text_dict)

            section["paragraphs"] = kept_paragraphs
                    


        # Captions block
        table_captions = []
        figure_captions = []
        captions = results.get("captions")
        for caption_dict in captions:
            caption = caption_dict.get("text")

            caption = self.clean_text(text= caption)

            caption_dict["text"] = caption

            if self.is_table_caption(caption_dict.get("text")):
                table_captions.append(caption_dict)

            else:
                figure_captions.append(caption_dict)



        # Table block
        tables = results.get("tables")
        for table_dict in tables:
            table = table_dict.get("text")

            table = self.clean_text(text= table)

            table_dict["text"] = table



        # Identify span data
        spans = self.concat_span_data_types(blocks= self.blocks)

        kept_spans = []
        for span in spans:
            text = span.get('text')
            text = self.clean_text(text = text)
            text = self.remove_heading_words(text=text)

            span['text'] = text
            
            if self.identify_references(text = text):
                references.append(span)
            else:
                kept_spans.append(span)




        # Remove empty paragraphs, then sections left with nothing
        for section in sections:
            section["paragraphs"] = [p for p in section["paragraphs"] if p["text"]]

        sections = [s for s in sections if s["paragraphs"]]

        tables = [t for t in tables if t["text"]]
        figure_captions = [c for c in figure_captions if c["text"]]
        table_captions = [c for c in table_captions if c["text"]]
        kept_spans = [s for s in kept_spans if s["text"]]
        references = [r for r in references if r["text"]]



        return {
            "sections": sections,
            "tables": tables,
            "figure_captions": figure_captions,
            "table_captions": table_captions,
            "spans": kept_spans,
            "references": references
        }



if __name__ == '__main__':
    from mof_rag.cache.cache import PaperCache
    from mof_rag.config.settings import Settings

    settings = Settings()


    INPUT_FILE = "/Users/jamesgodfrey/Documents/Code/knowledgegraphRAG/data/test/a-domenicano-the-crystal-structure-of-a-2-1-complex-of.pdf"
    
    
    paper_cache = PaperCache(cache_dir = settings.marker_cache_dir)

    cache = paper_cache.get_cache(input_file=INPUT_FILE)



    blocks, document = cache

        
        
    section_processor = SectionProcessor(
        blocks= blocks,
        document= document
    )

    results = section_processor.extract()

