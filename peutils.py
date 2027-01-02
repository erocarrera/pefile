"""peutils, Portable Executable utilities module.

Copyright (c) 2005-2024 Ero Carrera <ero.carrera@gmail.com>

All rights reserved.
"""
import mmap
import os
import re
import string
import urllib.request
import warnings
from pathlib import Path

import pefile

__author__ = "Ero Carrera"
__version__ = pefile.__version__
__contact__ = "ero.carrera@gmail.com"


class SignatureDatabase:
    """Load and store a parsed PEiD signature database.

    Usage:

        signatures = SignatureDatabase('/path/to/signature/file')

    and/or

        signatures = SignatureDatabase()
        signatures.load('/path/to/signature/file')

    Signature databases can be combined by performing multiple loads.

    The filename parameter can be a URL too. In that case the
    signature database will be downloaded from that location.
    """

    def __init__(self, filename=None, data=None):

        # RegExp to match a signature block
        self.parse_sig = re.compile(
            r"\[(.*?)\]\s+?signature\s*=\s*(.*?)(\s+\?\?)*\s*ep_only\s*=\s*(\w+)(?:\s*section_start_only\s*=\s*(\w+)|)",
            re.DOTALL,
        )

        # Signature information
        #
        # Signatures are stored as trees using dictionaries.
        #
        # keys are byte values, or (mask, value) tuples for nibble wildcards.
        # values for each key are either:
        #
        # * Other dictionaries of the same form for further
        #   bytes in the signature
        #
        # * A dictionary with a string as a key (packer name)
        #   and None as value to indicate a full signature

        self.signature_tree_eponly_false = {}
        self.signature_tree_eponly_true = {}
        self.signature_tree_section_start = {}

        self.signature_count_eponly_false = 0
        self.signature_count_eponly_true = 0
        self.signature_count_section_start = 0

        # The depth (length) of the longest signature
        self.max_depth = 0
        self.__has_nibble_wildcards = False

        self.__load(filename=filename, data=data)

    def generate_section_signatures(self, pe, name, sig_length=512):
        """Generates signatures for all the sections in a PE file.

        If the section contains any data a signature will be created
        for it. The signature name will be a combination of the
        parameter 'name' and the section number and its name.
        """
        section_signatures = []

        for idx, section in enumerate(pe.sections, start=1):
            if section.SizeOfRawData < sig_length:
                continue

            offset = section.PointerToRawData

            section_name = "".join(
                c for c in section.Name.decode("ascii", errors="ignore")
                if c in string.printable
            )
            sig_name = f"{name} Section({idx}/{len(pe.sections)},{section_name})"

            section_signatures.append(
                self.__generate_signature(
                    pe,
                    offset,
                    sig_name,
                    ep_only=False,
                    section_start_only=True,
                    sig_length=sig_length,
                ),
            )

        return "\n".join(section_signatures) + "\n"

    def generate_ep_signature(self, pe, name, sig_length=512):
        """Generate signature for the entry point of a PE file.

        Creates a signature whose name will be the parameter 'name'
        and the section number and its name.
        """
        offset = pe.get_offset_from_rva(pe.OPTIONAL_HEADER.AddressOfEntryPoint)

        return self.__generate_signature(
            pe, offset, name, ep_only=True, sig_length=sig_length,
        )

    @staticmethod
    def __generate_signature(
        pe, offset, name, ep_only=False, section_start_only=False, sig_length=512,
    ):

        data = pe.__data__[offset : offset + sig_length]

        signature_bytes = " ".join(f"{b:02x}" for b in data)

        return (
            f"[{name}]\n"
            f"signature = {signature_bytes}\n"
            f"ep_only = {'true' if ep_only else 'false'}\n"
            f"section_start_only = {'true' if section_start_only else 'false'}\n"
        )

    def match(self, pe, ep_only=True, section_start_only=False):
        """Matches and returns the exact match/matches.

        If ep_only is True the result will be a string with
        the packer name. Otherwise it will be a list of the
        form (file_offset, packer_name) specifying where
        in the file the signature was found.
        """
        matches = self.__match(pe, ep_only, section_start_only)

        # The last match (the most precise) from the
        # list of matches (if any) is returned
        if matches:
            if not ep_only:
                # Get the most exact match for each list of matches
                # at a given offset
                return [(match[0], match[1][-1]) for match in matches]

            return matches[1][-1]

        return None

    def match_all(self, pe, ep_only=True, section_start_only=False):
        """Matches and returns all the likely matches."""
        matches = self.__match(pe, ep_only, section_start_only)

        if matches:
            if not ep_only:
                # Get the most exact match for each list of matches
                # at a given offset
                return matches

            return matches[1]

        return None

    def __match(self, pe, ep_only, section_start_only):

        # Load the corresponding set of signatures
        # Either the one for ep_only equal to True or
        # to False
        if section_start_only is True:
            # Fetch the data of the executable as it would look once loaded in memory
            try:
                data = pe.__data__
            except Exception:
                raise

            # Load the corresponding tree of signatures
            signatures = self.signature_tree_section_start

            # Set the starting address to start scanning from
            scan_addresses = [section.PointerToRawData for section in pe.sections]

        elif ep_only is True:
            # Fetch the data of the executable as it would look once loaded in memory
            try:
                data = pe.get_memory_mapped_image()
            except Exception:
                raise

            # Load the corresponding tree of signatures
            signatures = self.signature_tree_eponly_true

            # Fetch the entry point of the PE file and the data
            # at the entry point
            ep = pe.OPTIONAL_HEADER.AddressOfEntryPoint

            # Set the starting address to start scanning from
            scan_addresses = [ep]

        else:
            data = pe.__data__

            signatures = self.signature_tree_eponly_false

            scan_addresses = range(len(data))

        # For each start address, check if any signature matches
        matches = []
        for idx in scan_addresses:
            result = self.__match_signature_tree(
                signatures, data[idx : idx + self.max_depth],
            )
            if result:
                matches.append((idx, result))

        # Return only the matched items found at the entry point if
        # ep_only is True (matches will have only one element in that
        # case)
        if ep_only is True and matches:
            return matches[0]

        return matches

    def match_data(self, code_data, ep_only=True, section_start_only=False):

        data = code_data
        scan_addresses = [0]

        # Load the corresponding set of signatures
        # Either the one for ep_only equal to True or to False
        if section_start_only:
            # Load the corresponding tree of signatures
            signatures = self.signature_tree_section_start

            # Set the starting address to start scanning from

        elif ep_only:
            # Load the corresponding tree of signatures
            signatures = self.signature_tree_eponly_true

        else:
            signatures = self.signature_tree_eponly_false
            scan_addresses = range(len(data))

        # For each start address, check if any signature matches
        matches = []
        for idx in scan_addresses:
            result = self.__match_signature_tree(
                signatures, data[idx : idx + self.max_depth],
            )
            if result:
                matches.append((idx, result))

        # Return only the matched items found at the entry point if
        # ep_only is True (matches will have only one element in that
        # case)
        if ep_only and matches:
            return matches[0]

        return matches

    def __match_signature_tree(self, signature_tree, data, depth=0):
        """Recursive function to find matches along the signature tree.

        signature_tree  is the part of the tree left to walk
        data    is the data being checked against the signature tree
        depth   keeps track of how far we have gone down the tree
        """
        matched_names = []
        match = signature_tree

        # Walk the bytes in the data and match them
        # against the signature
        for idx, byte in enumerate([b if isinstance(b, int) else ord(b) for b in data]):

            # If the tree is exhausted...
            if match is None:
                break

            # Get the next byte in the tree
            match_next = match.get(byte, None)

            # If None is among the values for the key
            # it means that a signature in the database
            # ends here and that there's an exact match.
            if None in list(match.values()):
                # idx represents how deep we are in the tree
                # names = [idx + depth]
                # For each of the item pairs we check
                # if it has an element other than None,
                # if not then we have an exact signature
                names = [name for name, value in match.items() if value is None]
                matched_names.append(names)

            # If a wildcard is found keep scanning the signature ignoring the byte
            if "??" in match:
                matched_names.extend(
                    self.__match_signature_tree(
                        match["??"], data[idx + 1 :], idx + depth + 1,
                    ),
                )

            if self.__has_nibble_wildcards:
                for wildcard in ((0xF0, byte & 0xF0), (0x0F, byte & 0x0F)):
                    if wildcard in match:
                        matched_names.extend(
                            self.__match_signature_tree(
                                match[wildcard], data[idx + 1 :], idx + depth + 1
                            )
                        )

            match = match_next

        # If we have any more packer name in the end of the signature tree
        # add them to the matches
        if match is not None and None in list(match.values()):
            # names = [idx + depth + 1]
            names = []
            for item in match.items():
                if item[1] is None:
                    names.append(item[0])
            matched_names.append(names)

        return matched_names

    def load(self, filename=None, data=None):
        """Load a PEiD signature file.

        Invoking this method on different files combines the signatures.
        """
        self.__load(filename=filename, data=data)

    def __load(self, filename=None, data=None):

        if filename is not None:
            # If the path does not exist, attempt to open a URL. Any OSError is
            # raised back to the user.
            if not Path(os.fsdecode(filename)).exists():
                with urllib.request.urlopen(filename) as sig_f:
                    sig_data = sig_f.read()
            else:
                with open(filename, "rb") as sig_f:
                    sig_data = sig_f.read()
        else:
            sig_data = data

        if isinstance(sig_data, (bytes, bytearray)):
            try:
                sig_data = sig_data.decode("utf-8")
            except UnicodeDecodeError:
                # Every byte is valid in Latin-1, and only the packer names can
                # contain non-ASCII characters.
                sig_data = sig_data.decode("latin-1")

        # If the file/URL could not be read or no "raw" data
        # was provided there's nothing else to do
        if not sig_data:
            return

        # Helper function to parse the signature bytes
        def to_byte(value):
            if len(value) == 2 and value != "??":
                if value[0] == "?":
                    self.__has_nibble_wildcards = True
                    return (0x0F, int(value[1], 16))
                if value[1] == "?":
                    self.__has_nibble_wildcards = True
                    return (0xF0, int(value[0], 16) << 4)
            if "?" in value:
                return value
            # V0 to V9 stand for a byte shown in the packer name, for example
            # "Version %v3.%v4".
            if re.fullmatch(r"V\d", value):
                return "??"
            return int(value, 16)

        # Parse all the signatures in the file
        matches = self.parse_sig.findall(sig_data)

        ignored_signatures = []

        # For each signature, get the details and load it into the signature tree
        for (
            packer_name,
            signature,
            superfluous_wildcards,
            ep_only,
            section_start_only,
        ) in matches:
            signature = signature.replace("\\n", "").strip()
            ep_only = bool(ep_only.strip().lower() == "true")
            section_start_only = bool(section_start_only == "true")

            try:
                signature_bytes = [to_byte(b) for b in signature.split()]
            except ValueError:
                # Some databases contain undocumented patterns (such as J1) or
                # plain text. Skip these signatures and load the others.
                ignored_signatures.append(packer_name)
                continue

            if section_start_only:
                tree = self.signature_tree_section_start
                self.signature_count_section_start += 1
            elif ep_only:
                tree = self.signature_tree_eponly_true
                self.signature_count_eponly_true += 1
            else:
                tree = self.signature_tree_eponly_false
                self.signature_count_eponly_false += 1

            depth = 0

            for idx, byte in enumerate(signature_bytes, start=1):
                if idx == len(signature_bytes):
                    tree[byte] = tree.get(byte, {})
                    tree[byte][packer_name] = None
                else:
                    tree[byte] = tree.get(byte, {})

                tree = tree[byte]
                depth += 1

            self.max_depth = max(self.max_depth, depth)

        if ignored_signatures:
            warnings.warn(
                f"Ignored {len(ignored_signatures)} signatures with unsupported "
                f"patterns, the first one is {ignored_signatures[0]!r}",
                stacklevel=3,
            )


def is_pe_file(sample):
    """The paper "Lost in the Loader: The Many Faces of the Windows PE File
    Format" identifices three broad operations performed by software on the PE
    format: structrual checks, compliance checks, and memory mapping.

    "As a rule of thumb, structural checks verify if a file is well formed,
    while compliance checks test whether the extracted information is valid and
    can be used to perform the task of the software. However, the boundary
    between structural and compliance checks is not always clear because of the
    ambiguities in the specifications ofthe PE Format that fails to declare the
    structure of a PE executablein a formal way. Despite this difficulty, we
    believe the distinction among the two types of checks can ease the
    discussions of the various aspects of our work."

    This function only does a rudimentary structural check of the
    IMAGE_DOS_SIGNATURE and IMAGE_NT_SIGNATURE.

    Note: The Windows loader does more complex checks and includes all three
    types of checks, and whether a PE file gets loaded varies between different
    versions.
    """

    if isinstance(sample, (str, os.PathLike)):
        stat = Path(os.fsdecode(sample)).stat()
        if stat.st_size == 0:
            return False
        fd = None
        try:
            fd = open(sample, "rb")
            fileno = fd.fileno()
            if hasattr(mmap, "MAP_PRIVATE"):
                # Unix
                __data__ = mmap.mmap(fileno, 0, mmap.MAP_PRIVATE)
            else:
                # Windows
                __data__ = mmap.mmap(fileno, 0, access=mmap.ACCESS_READ)
        finally:
            if fd is not None:
                fd.close()
    elif isinstance(sample, (bytearray, bytes)):
        __data__ = sample

    dos_header_data = __data__[:64]
    if len(dos_header_data) != 64:
        return False

    DOS_HEADER = pefile.PE.__unpack_data__(
        pefile.PE.__IMAGE_DOS_HEADER_format__, dos_header_data, file_offset=0
    )

    if not DOS_HEADER or DOS_HEADER.e_magic != pefile.IMAGE_DOS_SIGNATURE:
        return False

    if DOS_HEADER.e_lfanew > len(__data__):
        return False

    nt_headers_offset = DOS_HEADER.e_lfanew

    NT_HEADERS = pefile.PE.__unpack_data__(
        pefile.PE.__IMAGE_NT_HEADERS_format__,
        __data__[nt_headers_offset : nt_headers_offset + 4],
        file_offset=nt_headers_offset,
    )

    if not NT_HEADERS or not NT_HEADERS.Signature:
        return False

    return NT_HEADERS.Signature == pefile.IMAGE_NT_SIGNATURE


def is_suspicious(pe):
    """Unusual locations of import tables.

    Non-recognized section names
    Presence of long ASCII strings
    """
    relocations_overlap_entry_point = False
    sequential_relocs = 0

    # If relocation data is found and the entries go over the entry point, and also are very
    # continuous or point outside section's boundaries => it might imply that an obfuscation
    # trick is being used or the relocations are corrupt (maybe intentionally)
    if hasattr(pe, "DIRECTORY_ENTRY_BASERELOC"):
        for base_reloc in pe.DIRECTORY_ENTRY_BASERELOC:
            last_reloc_rva = None
            for reloc in base_reloc.entries:
                if reloc.rva <= pe.OPTIONAL_HEADER.AddressOfEntryPoint <= reloc.rva + 4:
                    relocations_overlap_entry_point = True

                if (
                    last_reloc_rva is not None
                    and last_reloc_rva <= reloc.rva <= last_reloc_rva + 4
                ):
                    sequential_relocs += 1

                last_reloc_rva = reloc.rva

    # If import tables or strings exist (are pointed to) to within the header or in the area
    # between the PE header and the first section that's suspicious
    #
    # IMPLEMENT

    warnings_while_parsing = False
    # If we have warnings, that's suspicious, some of those will be because of out-of-ordinary
    # values are found in the PE header fields
    # Things that are reported in warnings:
    # (parsing problems, special section characteristics i.e. W & X, uncommon values of fields,
    # unusual entrypoint, suspicious imports)
    warnings = pe.get_warnings()
    if warnings:
        warnings_while_parsing = True

    # If there are few or none (should come with a standard "density" of strings/kilobytes of data) longer (>8)
    # ASCII sequences that might indicate packed data, (this is similar to the entropy test in some ways but
    # might help to discard cases of legitimate installer or compressed data)

    # If compressed data (high entropy) and is_driver => uuuuhhh, nasty



def is_probably_packed(pe, section_entropy=7.4, packed_threshold=0.2):
    """The entropy of sections are analyzed to determine if they likely contain compressed data.

    The proportion of the total size of these
    (probably) compressed sections to the total file size (excluding any
    overlay) is calculated. If this proportion is greater than a threshold
    (default > 0.2) the PE file is likely packed or compressed.

    The section entropy default of 7.4 is empirical, based on looking at a few
    files packed by different packers. This and the packed threshold can be user
    specified.

    Args:
        pe: An instance of class PE.
        section_entropy: Threshold of a section being considered packed / compressed.
        packed_threshold: The proportion of the size of high-entropy sections to
            total file size, above which it is assumed that it could be an installer
            or a packed file.

    Returns:
        True if file is probably packed or contains compressed data, False otherwise.

    """
    # Calculate the length of the data up to the end of the last section in the
    # file. Overlay data won't be taken into account
    total_pe_data_length = len(pe.trim())
    # Assume that the file is packed when no data is available
    if not total_pe_data_length:
        return True

    # If some of the sections have high entropy and they make for more than 20% of the file's size
    # it's assumed that it could be an installer or a packed file

    total_compressed_data = 0
    for section in pe.sections:
        s_entropy = section.get_entropy()
        if s_entropy > section_entropy:
            total_compressed_data += len(section.get_data())

    has_significant_amount_of_compressed_data = False
    if (total_compressed_data / total_pe_data_length) > packed_threshold:
        has_significant_amount_of_compressed_data = True

    return has_significant_amount_of_compressed_data
