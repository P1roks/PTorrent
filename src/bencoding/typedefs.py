type BencodePrimitives = int | bytes
type BencodeList = list[BencodePrimitives | BencodeDict | BencodeList]
type BencodeDict = dict[bytes, BencodePrimitives | BencodeDict | BencodeList]
type Bencode = BencodePrimitives | BencodeList | BencodeDict
