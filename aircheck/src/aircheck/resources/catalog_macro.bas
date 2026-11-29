Option Explicit

' AirCheck recording catalog rebuild macro
' Scans the folder containing this workbook (recursively) for .m4a and .mp3 files
' and rebuilds the "All" sheet (first tab) and per-station sheets.
' Compatible with both Excel for Mac and Excel for Windows (no ActiveX/FSO required).

Public Sub RebuildCatalog()
    Dim basePath As String
    Dim sep As String
    Dim items As Collection
    Dim countItems As Long
    Dim arr() As Variant
    Dim i As Long
    Dim wsAll As Worksheet
    Dim usedNames As Collection
    Dim stations As Collection
    Dim stationKeys() As String
    Dim sIdx As Long
    Dim stName As String
    Dim wsSt As Worksheet
    Dim stCount As Long
    Dim stArr() As Variant
    Dim rowPtr As Long
    Dim prevCalc As XlCalculation
    Dim prevScreen As Boolean
    Dim prevAlerts As Boolean
    Dim errMsg As String

    basePath = ThisWorkbook.Path
    If Len(basePath) = 0 Or LCase$(Left$(basePath, 4)) = "http" Then
        MsgBox JpUnsavedError(), vbExclamation, "AirCheck"
        Exit Sub
    End If

    sep = Application.PathSeparator
    Do While Right$(basePath, 1) = sep
        basePath = Left$(basePath, Len(basePath) - 1)
    Loop

    prevScreen = Application.ScreenUpdating
    prevAlerts = Application.DisplayAlerts
    prevCalc = Application.Calculation

    On Error GoTo ErrHandler
    Application.ScreenUpdating = False
    Application.DisplayAlerts = False
    Application.Calculation = xlCalculationManual

    Set items = New Collection
    ScanFolderRecursive basePath, "", sep, items
    countItems = items.Count

    If countItems > 0 Then
        ReDim arr(1 To countItems, 1 To 6)
        For i = 1 To countItems
            Dim rec As Variant
            rec = items(i)
            arr(i, 1) = rec(0) ' recorded_at (broadcast datetime)
            arr(i, 2) = rec(1) ' station
            arr(i, 3) = rec(2) ' title
            arr(i, 4) = rec(3) ' filename
            arr(i, 5) = rec(4) ' duration (HH:MM:SS)
            arr(i, 6) = rec(5) ' size_mb
        Next i
        SortEntriesDesc arr, countItems
    End If

    ' Keep first worksheet so the macro button on it is preserved
    Set wsAll = ThisWorkbook.Worksheets(1)
    Set usedNames = New Collection

    Dim allName As String
    allName = SanitizeSheetName(JpAllSheetName(), usedNames)
    If wsAll.Name <> allName Then
        wsAll.Name = allName
    End If

    ' Delete existing station sheets (2nd sheet onwards)
    For i = ThisWorkbook.Worksheets.Count To 2 Step -1
        ThisWorkbook.Worksheets(i).Delete
    Next i

    PopulateSheet wsAll, arr, countItems, True

    ' Collect unique station names
    Set stations = New Collection
    If countItems > 0 Then
        For i = 1 To countItems
            stName = CStr(arr(i, 2))
            On Error Resume Next
            stations.Add stName, "K:" & stName
            On Error GoTo ErrHandler
        Next i
    End If

    If stations.Count > 0 Then
        ReDim stationKeys(1 To stations.Count)
        For sIdx = 1 To stations.Count
            stationKeys(sIdx) = CStr(stations(sIdx))
        Next sIdx
        SortStringsAsc stationKeys, stations.Count

        For sIdx = 1 To stations.Count
            stName = stationKeys(sIdx)
            stCount = 0
            For i = 1 To countItems
                If CStr(arr(i, 2)) = stName Then
                    stCount = stCount + 1
                End If
            Next i

            ReDim stArr(1 To stCount, 1 To 6)
            rowPtr = 0
            For i = 1 To countItems
                If CStr(arr(i, 2)) = stName Then
                    rowPtr = rowPtr + 1
                    stArr(rowPtr, 1) = arr(i, 1)
                    stArr(rowPtr, 2) = arr(i, 2)
                    stArr(rowPtr, 3) = arr(i, 3)
                    stArr(rowPtr, 4) = arr(i, 4)
                    stArr(rowPtr, 5) = arr(i, 5)
                    stArr(rowPtr, 6) = arr(i, 6)
                End If
            Next i

            Set wsSt = ThisWorkbook.Worksheets.Add(After:=ThisWorkbook.Worksheets(ThisWorkbook.Worksheets.Count))
            wsSt.Name = SanitizeSheetName(stName, usedNames)
            PopulateSheet wsSt, stArr, stCount, False
        Next sIdx
    End If

    wsAll.Activate
    wsAll.Range("A1").Select

    Application.Calculation = prevCalc
    Application.DisplayAlerts = prevAlerts
    Application.ScreenUpdating = prevScreen

    MsgBox JpDoneMessage(countItems, stations.Count), vbInformation, "AirCheck"
    Exit Sub

ErrHandler:
    errMsg = Err.Description
    Application.Calculation = prevCalc
    Application.DisplayAlerts = prevAlerts
    Application.ScreenUpdating = prevScreen
    MsgBox JpErrorPrefix() & errMsg, vbCritical, "AirCheck"
End Sub

Private Sub ScanFolderRecursive(ByVal rootPath As String, ByVal relPrefix As String, ByVal sep As String, ByRef items As Collection)
    Dim queue As Collection
    Dim depthQueue As Collection
    Dim qIdx As Long
    Dim curRel As String
    Dim curDepth As Long
    Dim curDir As String
    Dim subDirs As Collection
    Dim entryName As String
    Dim fullPath As String
    Dim childRel As String
    Dim attrVal As Long
    Dim isDir As Boolean
    Dim extLower As String
    Dim fSize As Double
    Dim fMtime As Date
    Dim hasMtime As Boolean
    Dim rec As Variant
    Const MAX_SCAN_DEPTH As Long = 10
    Const MAX_SCAN_DIRS As Long = 500

    Set queue = New Collection
    Set depthQueue = New Collection
    queue.Add relPrefix
    depthQueue.Add 0&
    qIdx = 1

    Do While qIdx <= queue.Count And qIdx <= MAX_SCAN_DIRS
        curRel = CStr(queue(qIdx))
        curDepth = CLng(depthQueue(qIdx))
        qIdx = qIdx + 1

        If Len(curRel) = 0 Then
            curDir = rootPath
        Else
            curDir = rootPath & sep & Replace(curRel, "/", sep)
        End If

        Set subDirs = New Collection

        On Error Resume Next
#If Mac Then
        entryName = Dir(curDir & sep, vbDirectory)
#Else
        entryName = Dir(curDir & sep & "*", vbDirectory)
#End If
        On Error GoTo 0

        Do While Len(entryName) > 0
            If entryName <> "." And entryName <> ".." And Left$(entryName, 1) <> "." Then
                fullPath = curDir & sep & entryName
                If Len(curRel) = 0 Then
                    childRel = entryName
                Else
                    childRel = curRel & "/" & entryName
                End If

                isDir = False
                On Error Resume Next
                attrVal = GetAttr(fullPath)
                If Err.Number = 0 Then
                    isDir = ((attrVal And vbDirectory) = vbDirectory)
                End If
                Err.Clear
                On Error GoTo 0

                If isDir Then
                    subDirs.Add childRel
                Else
                    extLower = LCase$(GetExtension(entryName))
                    If extLower = ".m4a" Or extLower = ".mp3" Then
                        fSize = 0#
                        hasMtime = False
                        On Error Resume Next
                        fSize = CDbl(FileLen(fullPath))
                        If Err.Number <> 0 Then
                            fSize = 0#
                            Err.Clear
                        End If
                        fMtime = FileDateTime(fullPath)
                        If Err.Number = 0 Then
                            hasMtime = True
                        Else
                            Err.Clear
                        End If
                        On Error GoTo 0

                        rec = ParseRecordingEntry(fullPath, childRel, entryName, fSize, hasMtime, fMtime)
                        items.Add rec
                    End If
                End If
            End If

            On Error Resume Next
            entryName = Dir()
            If Err.Number <> 0 Then
                entryName = ""
                Err.Clear
            End If
            On Error GoTo 0
        Loop

        If curDepth < MAX_SCAN_DEPTH Then
            Dim k As Long
            For k = 1 To subDirs.Count
                If queue.Count >= MAX_SCAN_DIRS Then Exit For
                queue.Add subDirs(k)
                depthQueue.Add curDepth + 1
            Next k
        End If
    Loop
End Sub

Private Function ParseRecordingEntry(ByVal fullPath As String, ByVal relPath As String, ByVal fileName As String, ByVal sizeBytes As Double, ByVal hasMtime As Boolean, ByVal fallbackMtime As Date) As Variant
    Dim dotPos As Long
    Dim stem As String
    Dim ext As String
    Dim slashPos As Long
    Dim station As String
    Dim title As String
    Dim recordedAt As String
    Dim closePos As Long
    Dim tsRaw As String
    Dim restTitle As String
    Dim afterBracket As String
    Dim lastUs As Long
    Dim tailPart As String
    Dim matched As Boolean
    Dim sizeMb As Double

    dotPos = InStrRev(fileName, ".")
    If dotPos > 1 Then
        stem = Left$(fileName, dotPos - 1)
        ext = UCase$(Mid$(fileName, dotPos + 1))
    Else
        stem = fileName
        ext = "M4A"
    End If

    slashPos = InStrRev(relPath, "/")
    If slashPos > 1 Then
        station = Replace(Left$(relPath, slashPos - 1), "/", " ")
    Else
        station = ""
    End If

    title = stem
    recordedAt = ""
    matched = False

    ' Primary pattern (original app): [station]title_YYYYMMDDHHMMSS[_N]
    If Left$(stem, 1) = "[" Then
        closePos = InStr(2, stem, "]")
        If closePos > 2 And Len(stem) > closePos Then
            afterBracket = Mid$(stem, closePos + 1)
            ' Strip optional collision suffix _N
            lastUs = InStrRev(afterBracket, "_")
            If lastUs > 16 Then
                tailPart = Mid$(afterBracket, lastUs + 1)
                If Len(tailPart) > 0 And IsAllDigits(tailPart) And Len(tailPart) <> 14 Then
                    If Mid$(afterBracket, lastUs - 15, 1) = "_" And IsDigits14(Mid$(afterBracket, lastUs - 14, 14)) Then
                        afterBracket = Left$(afterBracket, lastUs - 1)
                    End If
                End If
            End If
            If Len(afterBracket) >= 16 Then
                If Mid$(afterBracket, Len(afterBracket) - 14, 1) = "_" Then
                    tsRaw = Right$(afterBracket, 14)
                    If IsDigits14(tsRaw) Then
                        restTitle = Left$(afterBracket, Len(afterBracket) - 15)
                        If Len(restTitle) > 0 Then
                            If Len(station) = 0 Then
                                station = Mid$(stem, 2, closePos - 2)
                            End If
                            title = restTitle
                            recordedAt = FormatTimestamp14(tsRaw)
                            matched = True
                        End If
                    End If
                End If
            End If
        End If
    End If

    ' Legacy pattern fallback: [station]_YYYYMMDDHHMMSS_title
    If Not matched And Left$(stem, 1) = "[" Then
        closePos = InStr(2, stem, "]_")
        If closePos > 2 Then
            If Len(stem) >= closePos + 17 Then
                tsRaw = Mid$(stem, closePos + 2, 14)
                If Mid$(stem, closePos + 16, 1) = "_" And IsDigits14(tsRaw) Then
                    restTitle = Mid$(stem, closePos + 17)
                    If Len(restTitle) > 0 Then
                        If Len(station) = 0 Then
                            station = Mid$(stem, 2, closePos - 2)
                        End If
                        title = restTitle
                        recordedAt = FormatTimestamp14(tsRaw)
                    End If
                End If
            End If
        End If
    End If

    If Len(recordedAt) = 0 And hasMtime Then
        recordedAt = Format$(fallbackMtime, "yyyy-mm-dd hh:nn:ss")
    End If
    If Len(station) = 0 Then
        station = JpUnclassified()
    End If

    If sizeBytes < 0# Then sizeBytes = 0#
    sizeMb = Round(sizeBytes / 1048576#, 2)

    Dim durStr As String
    durStr = ""
    If ext = "M4A" Then
        durStr = FormatDurationSec(ReadMp4DurationSec(fullPath))
    End If

    ParseRecordingEntry = Array(recordedAt, station, title, fileName, durStr, sizeMb)
End Function

Private Function FormatDurationSec(ByVal sec As Double) As String
    Dim total As Long
    Dim h As Long, m As Long, s As Long
    If sec <= 0# Then
        FormatDurationSec = ""
        Exit Function
    End If
    total = CLng(Round(sec, 0))
    h = total \ 3600
    m = (total Mod 3600) \ 60
    s = total Mod 60
    FormatDurationSec = Format$(h, "00") & ":" & Format$(m, "00") & ":" & Format$(s, "00")
End Function

Private Function ReadU32BE(ByRef buf() As Byte, ByVal idx As Long) As Double
    ReadU32BE = CDbl(buf(idx)) * 16777216# + CDbl(buf(idx + 1)) * 65536# + CDbl(buf(idx + 2)) * 256# + CDbl(buf(idx + 3))
End Function

Private Function ReadMp4DurationSec(ByVal fullPath As String) As Double
    Dim fn As Integer
    Dim fLen As Double
    Dim pos As Double
    Dim hdr(0 To 7) As Byte
    Dim boxSize As Double
    Dim boxType As String
    Dim endPos As Double
    Dim cPos As Double
    Dim cSize As Double
    Dim cType As String
    Dim payload(0 To 31) As Byte
    Dim ver As Byte
    Dim ts As Double
    Dim dur As Double

    ReadMp4DurationSec = 0#
    On Error GoTo FailRead
    fLen = CDbl(FileLen(fullPath))
    If fLen < 16# Or fLen > 2147483647# Then Exit Function

    fn = FreeFile
    Open fullPath For Binary Access Read As #fn
    pos = 1#
    Do While pos + 7# <= fLen
        If pos > 2147483647# Then Exit Do
        Get #fn, CLng(pos), hdr
        boxSize = ReadU32BE(hdr, 0)
        boxType = Chr$(hdr(4)) & Chr$(hdr(5)) & Chr$(hdr(6)) & Chr$(hdr(7))
        If boxSize = 0# Then
            boxSize = fLen - pos + 1#
        ElseIf boxSize = 1# Then
            ' 64-bit extended size not expected for short audio; skip safely
            Exit Do
        End If
        If boxSize < 8# Or pos + boxSize - 1# > fLen Then Exit Do

        If boxType = "moov" Then
            endPos = pos + boxSize - 1#
            cPos = pos + 8#
            Do While cPos + 7# <= endPos
                If cPos > 2147483647# Then Exit Do
                Get #fn, CLng(cPos), hdr
                cSize = ReadU32BE(hdr, 0)
                cType = Chr$(hdr(4)) & Chr$(hdr(5)) & Chr$(hdr(6)) & Chr$(hdr(7))
                If cSize = 0# Then cSize = endPos - cPos + 1#
                If cSize < 8# Or cPos + cSize - 1# > endPos Then Exit Do
                If cType = "mvhd" And cSize >= 28# Then
                    If cPos + 8# > 2147483647# Then Exit Do
                    Get #fn, CLng(cPos + 8#), payload
                    ver = payload(0)
                    If ver = 0 Then
                        ts = ReadU32BE(payload, 12)
                        dur = ReadU32BE(payload, 16)
                    ElseIf ver = 1 Then
                        ts = ReadU32BE(payload, 20)
                        dur = ReadU32BE(payload, 24) * 4294967296# + ReadU32BE(payload, 28)
                    End If
                    If ts > 0# And dur > 0# Then
                        ReadMp4DurationSec = dur / ts
                    End If
                    Exit Do
                End If
                cPos = cPos + cSize
            Loop
            Exit Do
        End If
        pos = pos + boxSize
    Loop
    Close #fn
    Exit Function

FailRead:
    On Error Resume Next
    If fn <> 0 Then Close #fn
    ReadMp4DurationSec = 0#
End Function

Private Function GetExtension(ByVal fileName As String) As String
    Dim p As Long
    p = InStrRev(fileName, ".")
    If p > 0 Then
        GetExtension = Mid$(fileName, p)
    Else
        GetExtension = ""
    End If
End Function

Private Function IsAllDigits(ByVal s As String) As Boolean
    Dim i As Long
    Dim ch As String
    If Len(s) = 0 Then
        IsAllDigits = False
        Exit Function
    End If
    For i = 1 To Len(s)
        ch = Mid$(s, i, 1)
        If ch < "0" Or ch > "9" Then
            IsAllDigits = False
            Exit Function
        End If
    Next i
    IsAllDigits = True
End Function

Private Function IsDigits14(ByVal s As String) As Boolean
    Dim i As Long
    Dim ch As String
    If Len(s) <> 14 Then
        IsDigits14 = False
        Exit Function
    End If
    For i = 1 To 14
        ch = Mid$(s, i, 1)
        If ch < "0" Or ch > "9" Then
            IsDigits14 = False
            Exit Function
        End If
    Next i
    IsDigits14 = True
End Function

Private Function FormatTimestamp14(ByVal ts As String) As String
    Dim y As Long, m As Long, d As Long, hh As Long, mm As Long, ss As Long
    y = CLng(Mid$(ts, 1, 4))
    m = CLng(Mid$(ts, 5, 2))
    d = CLng(Mid$(ts, 7, 2))
    hh = CLng(Mid$(ts, 9, 2))
    mm = CLng(Mid$(ts, 11, 2))
    ss = CLng(Mid$(ts, 13, 2))
    If y < 1900 Or m < 1 Or m > 12 Or d < 1 Or d > 31 Or hh > 23 Or mm > 59 Or ss > 59 Then
        FormatTimestamp14 = ""
        Exit Function
    End If
    FormatTimestamp14 = Mid$(ts, 1, 4) & "-" & Mid$(ts, 5, 2) & "-" & Mid$(ts, 7, 2) & _
        " " & Mid$(ts, 9, 2) & ":" & Mid$(ts, 11, 2) & ":" & Mid$(ts, 13, 2)
End Function

Private Sub SortEntriesDesc(ByRef arr() As Variant, ByVal n As Long)
    Dim gap As Long, i As Long, j As Long, c As Long
    Dim tmp(1 To 6) As Variant
    Dim keyA As String, keyB As String

    gap = n \ 2
    Do While gap > 0
        For i = gap + 1 To n
            For c = 1 To 6
                tmp(c) = arr(i, c)
            Next c
            keyB = CStr(tmp(1)) & ChrW(1) & CStr(tmp(4))
            j = i
            Do While j > gap
                keyA = CStr(arr(j - gap, 1)) & ChrW(1) & CStr(arr(j - gap, 4))
                If StrComp(keyA, keyB, vbBinaryCompare) < 0 Then
                    For c = 1 To 6
                        arr(j, c) = arr(j - gap, c)
                    Next c
                    j = j - gap
                Else
                    Exit Do
                End If
            Loop
            For c = 1 To 6
                arr(j, c) = tmp(c)
            Next c
        Next i
        gap = gap \ 2
    Loop
End Sub

Private Sub SortStringsAsc(ByRef arr() As String, ByVal n As Long)
    Dim gap As Long, i As Long, j As Long
    Dim tmp As String

    gap = n \ 2
    Do While gap > 0
        For i = gap + 1 To n
            tmp = arr(i)
            j = i
            Do While j > gap
                If StrComp(arr(j - gap), tmp, vbBinaryCompare) > 0 Then
                    arr(j) = arr(j - gap)
                    j = j - gap
                Else
                    Exit Do
                End If
            Loop
            arr(j) = tmp
        Next i
        gap = gap \ 2
    Loop
End Sub

Private Function SanitizeSheetName(ByVal rawName As String, ByRef usedNames As Collection) As String
    Dim cleaned As String
    Dim i As Long
    Dim ch As String
    Dim invalidChars As String
    Dim baseName As String
    Dim candidate As String
    Dim counter As Long
    Dim suffix As String

    invalidChars = "[]:*?/\"
    cleaned = Trim$(rawName)
    For i = 1 To Len(invalidChars)
        ch = Mid$(invalidChars, i, 1)
        cleaned = Replace(cleaned, ch, "_")
    Next i
    Do While Left$(cleaned, 1) = "'"
        cleaned = Mid$(cleaned, 2)
    Loop
    Do While Right$(cleaned, 1) = "'"
        cleaned = Left$(cleaned, Len(cleaned) - 1)
    Loop

    If Len(cleaned) = 0 Then
        cleaned = JpUnclassified()
    End If

    baseName = Left$(cleaned, 31)
    candidate = baseName
    counter = 2
    Do While CollectionHasKey(usedNames, LCase$(candidate))
        suffix = "_" & CStr(counter)
        candidate = Left$(baseName, 31 - Len(suffix)) & suffix
        counter = counter + 1
    Loop
    usedNames.Add True, LCase$(candidate)
    SanitizeSheetName = candidate
End Function

Private Function CollectionHasKey(ByRef col As Collection, ByVal key As String) As Boolean
    Dim dummy As Variant
    On Error Resume Next
    dummy = col(key)
    CollectionHasKey = (Err.Number = 0)
    Err.Clear
    On Error GoTo 0
End Function

Private Function SanitizeCellText(ByVal val As Variant) As String
    Dim s As String
    Dim ch As String
    s = CStr(val)
    If Len(s) > 0 Then
        ch = Left$(s, 1)
        If ch = "=" Or ch = "+" Or ch = "-" Or ch = "@" Or ch = vbTab Or ch = vbCr Then
            SanitizeCellText = "'" & s
            Exit Function
        End If
    End If
    SanitizeCellText = s
End Function

Private Sub PopulateSheet(ByRef ws As Worksheet, ByRef arr() As Variant, ByVal countItems As Long, ByVal isFirstSheet As Boolean)
    Dim headers As Variant
    Dim colIdx As Long
    Dim maxRow As Long
    Dim minWidths As Variant
    Dim r As Long
    Dim maxLen As Double
    Dim vLen As Double
    Dim sVal As String

    If ws.AutoFilterMode Then
        ws.AutoFilterMode = False
    End If
    ws.Cells.Clear

    headers = JpHeaders()
    For colIdx = 1 To 6
        With ws.Cells(1, colIdx)
            .Value = headers(colIdx - 1)
            .Font.Bold = True
            .Font.Color = RGB(31, 41, 55)
            .Interior.Color = RGB(220, 232, 247)
            .VerticalAlignment = xlCenter
        End With
    Next colIdx

    If isFirstSheet Then
        ws.Rows(1).RowHeight = 26
    End If

    If countItems > 0 Then
        For r = 1 To countItems
            For colIdx = 1 To 5
                arr(r, colIdx) = SanitizeCellText(arr(r, colIdx))
            Next colIdx
        Next r
        ws.Range(ws.Cells(2, 1), ws.Cells(countItems + 1, 5)).NumberFormat = "@"
        ws.Range(ws.Cells(2, 1), ws.Cells(countItems + 1, 6)).Value = arr
        ws.Range(ws.Cells(2, 6), ws.Cells(countItems + 1, 6)).NumberFormat = "#,##0.00"" MB"""
    End If

    maxRow = countItems + 1
    ws.Range(ws.Cells(1, 1), ws.Cells(maxRow, 6)).AutoFilter

    ' Freeze top row
    ws.Activate
    With ActiveWindow
        .FreezePanes = False
        .SplitColumn = 0
        .SplitRow = 1
        .FreezePanes = True
    End With

    minWidths = Array(20, 18, 34, 38, 12, 14)
    For colIdx = 1 To 6
        maxLen = CDbl(minWidths(colIdx - 1))
        For r = 1 To maxRow
            sVal = CStr(ws.Cells(r, colIdx).Value)
            vLen = VisualWidth(sVal) + 2
            If vLen > maxLen Then maxLen = vLen
        Next r
        If maxLen > 70 Then maxLen = 70
        ws.Columns(colIdx).ColumnWidth = maxLen
    Next colIdx

    If isFirstSheet Then
        ws.Columns(7).ColumnWidth = 20
    End If
End Sub

Private Function VisualWidth(ByVal s As String) As Double
    Dim i As Long
    Dim w As Double
    w = 0
    For i = 1 To Len(s)
        If AscW(Mid$(s, i, 1)) > 127 Or AscW(Mid$(s, i, 1)) < 0 Then
            w = w + 2
        Else
            w = w + 1
        End If
    Next i
    VisualWidth = w
End Function

' --- Locale-independent Japanese string helpers (using ChrW) ---

Private Function JpAllSheetName() As String
    ' 一覧（すべて）
    JpAllSheetName = ChrW(&H4E00) & ChrW(&H89A7) & ChrW(&HFF08) & _
        ChrW(&H3059) & ChrW(&H3079) & ChrW(&H3066) & ChrW(&HFF09)
End Function

Private Function JpUnclassified() As String
    ' 未分類
    JpUnclassified = ChrW(&H672A) & ChrW(&H5206) & ChrW(&H985E)
End Function

Private Function JpHeaders() As Variant
    ' 放送日時, ラジオ局, 番組名, ファイル名, 長さ, サイズ
    JpHeaders = Array( _
        ChrW(&H653E) & ChrW(&H9001) & ChrW(&H65E5) & ChrW(&H6642), _
        ChrW(&H30E9) & ChrW(&H30B8) & ChrW(&H30AA) & ChrW(&H5C40), _
        ChrW(&H756A) & ChrW(&H7D44) & ChrW(&H540D), _
        ChrW(&H30D5) & ChrW(&H30A1) & ChrW(&H30A4) & ChrW(&H30EB) & ChrW(&H540D), _
        ChrW(&H9577) & ChrW(&H3055), _
        ChrW(&H30B5) & ChrW(&H30A4) & ChrW(&H30BA) _
    )
End Function

Private Function JpUnsavedError() As String
    ' ローカルフォルダに保存されたブックで実行してください。
    JpUnsavedError = ChrW(&H30ED) & ChrW(&H30FC) & ChrW(&H30AB) & ChrW(&H30EB) & _
        ChrW(&H30D5) & ChrW(&H30A9) & ChrW(&H30EB) & ChrW(&H30C0) & ChrW(&H306B) & _
        ChrW(&H4FDD) & ChrW(&H5B58) & ChrW(&H3055) & ChrW(&H308C) & ChrW(&H305F) & _
        ChrW(&H30D6) & ChrW(&H30C3) & ChrW(&H30AF) & ChrW(&H3067) & ChrW(&H5B9F) & _
        ChrW(&H884C) & ChrW(&H3057) & ChrW(&H3066) & ChrW(&H304F) & ChrW(&H3060) & _
        ChrW(&H3055) & ChrW(&H3044) & ChrW(&H3002)
End Function

Private Function JpDoneMessage(ByVal totalCount As Long, ByVal stationCount As Long) As String
    ' 録音一覧を再構築しました（計 N 件 / M 局）。
    JpDoneMessage = ChrW(&H9332) & ChrW(&H97F3) & ChrW(&H4E00) & ChrW(&H89A7) & _
        ChrW(&H3092) & ChrW(&H518D) & ChrW(&H69CB) & ChrW(&H7BC9) & ChrW(&H3057) & _
        ChrW(&H307E) & ChrW(&H3057) & ChrW(&H305F) & ChrW(&HFF08) & ChrW(&H8A08) & " " & _
        CStr(totalCount) & " " & ChrW(&H4EF6) & " / " & CStr(stationCount) & " " & _
        ChrW(&H5C40) & ChrW(&HFF09) & ChrW(&H3002)
End Function

Private Function JpErrorPrefix() As String
    ' 一覧の再構築中にエラーが発生しました:
    JpErrorPrefix = ChrW(&H4E00) & ChrW(&H89A7) & ChrW(&H306E) & ChrW(&H518D) & _
        ChrW(&H69CB) & ChrW(&H7BC9) & ChrW(&H4E2D) & ChrW(&H306B) & ChrW(&H30A8) & _
        ChrW(&H30E9) & ChrW(&H30FC) & ChrW(&H304C) & ChrW(&H767A) & ChrW(&H751F) & _
        ChrW(&H3057) & ChrW(&H307E) & ChrW(&H3057) & ChrW(&H305F) & ": "
End Function
