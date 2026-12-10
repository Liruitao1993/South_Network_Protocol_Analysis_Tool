
## TECHNICAL REPORT

## Companion Specification

## for Energy Metering

## COSEM

## Glossary of Terms

> 

> device

> language

> message

> specification

## Table of Contents

## 1.

## Introduction 4

## 1.1 Foreword 4

## 1.2 Scope 4

## 1.3 Revision History 4

## 2.

## References 5

## 3.

## Terms, definitions and abbreviations 6

## 3.1 Terms and definitions 6

## 3.2 Abbreviations 24

## 1. Introduction

## 1.1 Foreword

## Copyright:

## This document is confidential. It may not be copied, nor handed over to persons outside the stan-

## dardisation environment.

## The copyright is enforced by national and international law. The "Berne Convention for the Protec-

## tion of Literary and Artistic Works", which is signed by 121 countries world-wide, and other treaties

## apply.

## 1.2 Scope

This Glossary reflects the most important terms used in DLMS UA 1000, and in International Standards of the IEC 62056 series, published by TC13. These terms are mainly related to data exchange with metering equipment for meter reading, tariff and load control using DLMS/COSEM.

## 1.3 Revision History

> Version

> Date

> Author

> Comment

> First Edition

> 2003-10-29

> DLMS-UA

> Initial version (equivalent to draft IEC 62051-1, CDV)

## 2. References

The following referenced documents are indispensable for the application of this document. For dated references, only the edition cited applies. For undated references, the latest edition of the referenced document (including any amendments) applies.

IEC 61334-4-41:1996 Distribution automation using distribution line carrier systems - Part 4: Data communication protocols - Section 41: Application protocol - Distribution line message specification

IEC/TR 62051:1999, Electricity metering –Glossary of terms

IEC 62056-21:2002, Electricity metering – Data exchange for meter reading, tariff and load control – Part 21: Direct local data exchange

IEC 62056-42:2002, Electricity metering – Data exchange for meter reading, tariff and load control – Part 42: Physical layer services and procedures for connection oriented asynchronous data exchange

IEC 62056-46:2002, Electricity metering – Data exchange for meter reading, tariff and load control – Part 46: Data link layer using HDLC-protocol

IEC 62056-47, Electricity metering – Data exchange for meter reading, tariff and load control – Part 47: COSEM Transport layer1

IEC 62056-53:2002, Electricity metering – Data exchange for meter reading, tariff and load control – Part 53: COSEM Application layer

IEC 62056-53 Amd.1, Electricity metering – Data exchange for meter reading, tariff and load control – Part 53: COSEM Application layer1

IEC 62056-61:2002, Electricity metering – Data exchange for meter reading, tariff and load control – Part 61: OBIS Object Identification System

IEC 62056-62:2002, Electricity metering – Data exchange for meter reading, tariff and load control – Part 62: Interface Classes

IEC 60050-714:1992, International Electrotechnical Vocabulary (IEV) - Chapter 714: Switching and signalling in telecommunications

IEC 60050-716-1:1995, International Electrotechnical Vocabulary (IEV) - Chapter 716-1: Integrated services digital network (ISDN) - Part 1: General aspects

ANSI C12.19:1997 / IEEE 1377:1998, Utility industry end device data tables

## 3. Terms, definitions and abbreviations

## 3.1 Terms and definitions

For the purpose of data exchange with metering equipment, using DLMS/COSEM, the following definitions apply:

### 3.1.1 3-layer, connection-oriented, HDLC based profile [IEC 62056-46]

A communication profile based on the OSI collapsed architecture, which consists of a physical layer, a data link layer based on the HDLC standard and the COSEM application layer containing the connection-oriented Application Control Service Element (ACSE).

### 3.1.2 Abstract data and objects [IEC 62056-61] [IEC 62056-62]

Abstract data are data other than measurement values. They may be related to an energy type. Abstract data are modelled using abstract interface objects.

### 3.1.3 ACTION [IEC 62056-53]

An xDLMS data communication service used with logical name (LN) referencing for the invocation of methods of COSEM interface objects. The availability of this service is indicated in the xDLMS conformance block and its use is negotiated upon application as sociation establishment.

### 3.1.4 Activation mask [IEC 62056-62]

An element of the mask_list attribute of the COSEM interface class “Register activation”. Activation masks define which “Register”, “Extended Register” and “Demand Register” objects are enabled when an activation mask is active. Masks can be added to or deleted from the mask list. At any time, only one mask is active.

### 3.1.5 Activity calendar [IEC 62056-62]

A COSEM interface class used to model handling of different tariff structures. It defines scheduled actions inside the meter, which follow the classical way of calendar based schedules by defining seasons, weeks etc. An “Activity calendar” object may coexist with the more general object “Schedule” and it can even overlap with it.

### 3.1.6 Application association (AA) [IEC 62056-53] [IEC 62056-62]

A logical connection between two application processes, defining the context of the information exchange. In DLMS/COSEM, application associations are always established by the client application process, using the COSEM-OPEN services. Application associations are identified by lower layer addresses (SAP-s).

### 3.1.7 Application Association Request (AARQ) [IEC 62056-53]

An application protocol data unit (APDU) sent by the client application layer to the server application layer, as a result of invoking the COSEM-OPEN.request service. It holds the parameters defining the proposed application context and xDLMS context. It is carried by the supporting layer.

### 3.1.8 Application Association Response (AARE) [IEC 62056-53]

An application protocol data unit (APDU) which may be sent by the server application layer to the client application layer proposing the association, as a result of invoking the COSEMOPEN.response service. It holds the parameters of the negotiated application context and xDLMS context, or in case of failure, diagnostic information. It is carried by the supporting layer.

### 3.1.9 Application context [IEC 62056-53]

A common set of rules that govern the data exchange in a given application association. In DLMS/COSEM, application contexts are pre-defined and they are identified by the Application_Context_Name parameter of the COSEM-OPEN service.

### 3.1.10 Application Control Service Element (ACSE) [IEC 62056-53]

A service element of the application layer, controlling the establishment and release of application associations.

### 3.1.11 Association LN [IEC 62056-62]

A COSEM interface class used to model application associations between client and server application processes when the server uses logical name (LN) referencing. A COSEM Logical Device has one instance of this IC for each association the device is able to support. An Association LN object holds the parameters of the application association context and the xDLMS context, it provides a list of COSEM objects available within the given application association together with access rights to their attributes and methods, and it handles the authentication process. See also Association SN.

### 3.1.12 Association SN [IEC 62056-62]

A COSEM interface class used to model application associations between client and server application processes when the server uses short name (SN) referencing. A COSEM Logical Device has one instance of this IC for each association the device is able to support. An Association SN object provides a list of COSEM objects available within the given association and it has specific methods to provide information about access rights to their attributes and methods and to handle the authentication process. See also Association LN.

### 3.1.13 Attribute [IEC 62056-62]

An element of an interface object, having a defined meaning, together with the data type to be used and a statement of the set of possible values it may take. In COSEM, the first attribute of each object is the logical name. See also Method.

### 3.1.14 Attribute_0 reference [IEC 62056-53]

A feature provided by xDLMS to refer to all public attributes of an interface object in a single GET or SET service. The availability of this feature is indicated in the xDLMS conformance block and its use is negotiated upon application association establishment. See also Multiple references.

### 3.1.15 Attribute descriptor [IEC 62056-53]

A parameter of the xDLMS attribute-related GET and SET services, used with logical name (LN) referencing. An attribute is fully identified by the COSEM interface class identifier, the COSEM object instance identifier (logical name) and the attribute identifier within the given object. GET and SET services may access the whole attribute, or only a part of it (selective access). A GET and SET service may refer to one attribute only, or several attributes. In this latter case, the GET/SET.request service includes a list of attribute descriptors.

### 3.1.16 Authentication [IEC 62056-53] [IEC 62056-62]

A process to establish the true identity of the communicating partners before requesting and provi ding data communication services. It is one element of the security mechanisms provided by DLMS/COSEM. There are three levels of authentication security defined:

• lowest level security: in this case neither the client nor the server is identified; • Low Level Security (LLS, see definition); • High Level Security (HLS, see definition).

### 3.1.17 Automatic capturing [IEC 62056-62]

A concept used in relation with interface class "Profile Generic". When automatic capturing is chosen, the capture_objects are collected periodically, as defined by the capture_period attribute. See also capture_objects.

### 3.1.18 Base_name [IEC 62056-62]

When short name (SN) referencing is used, the base_name determines the short name to which the logical name attribute of a COSEM interface object in the server is mapped. The other attributes and the methods of the object are mapped to short names with an offset defined for each COSEM interface class. This mapping is done for each object during the implementation phase of the server. The base_names for each object are retrieved by reading the object_list attribute of the Association SN object.

### 3.1.19 Billing period identifier [IEC 62056-61]

In COSEM, values related to one or more previous billing periods are identified by the value group F of the OBIS code identifying objects, generally profiles, holding historical data.

### 3.1.20 Block transfer [IEC 62056-46] [IEC 62056-53]

A method to transfer long service parameters, not fitting in the maximum PDU size. When LN referencing is used, an application layer level block transfer is defined with the GET service in the server to client direction, with the SET service in the client to server direction and with the ACTION service in both directions. The availability of this feature is indicated in the xDLMS conformance block and its use is negotiated upon application association establishment. When

transfer is defined in a transparent manner to the application layer, for the direction server to client.

### 3.1.21 Calendar [IEC 62056-62]

See "Activity calendar".

### 3.1.22 Capture [IEC 62056-62]

A method of the COSEM interface class “Profile generic”, which, when invoked, copies the values of capture_object into the buffer by reading the specified attributes (or, if the attribute is the complex one, the part of the attribute defined by the data index).

### 3.1.23 Capture_object [IEC 62056-62]

An attribute of a "Data", "Register", "Extended register", "Demand register", "Clock" or "Profile generic" object captured into the buffer of a "Profile generic object".

### 3.1.24 Challenge [IEC 62056-62]

An information passed from the client to the server and from the server to the client when the High Level Security (HLS) authentication mechanism is used. The challenges are processed by both parties in a secret way and the result are sent back.

### 3.1.25 Channel [IEC 62056-61]

A measuring input of a physical or logical metering device, used to measure energy from different sources, to be identified and handled separately. The channel is identified by group B of the OBIS code.

### 3.1.26 Class_Id [IEC 62056-62]

The identifier of a COSEM interface class characterised by a specific set of attributes and methods. COSEM objects are instances of COSEM interface classes. A COSEM object is unambiguously identified with the class_id of the interface class to which it belongs and its logical name (COSEM instance identifier).

### 3.1.27 Client [IEC 62056-42] [IEC 62056-46] [IEC 62056-53]

In DLMS/COSEM, data exchange between metering equipment and data collection systems is based on the client/server paradigm. The client is an application process running in the data collection system, the server is an application process running in the metering equipment and providing a view of the resources of the meter as available through its communication interfaces. The client application process requests remote services from the server, which provides them.

### 3.1.28 Client management application process [IEC 62056-46] [IEC 62056-53]

A client application process having a reserved address. It’s role is to support event notification from the servers.

### 3.1.29 Clock [IEC 62056-62]

A COSEM interface class modelling the handling of all date and time related information.

### 3.1.30 Communication profile [IEC 62056-53]

A given set of protocol layers, including the application layer. It is characterised by the type of the layers and by the Application Control Service Element of the application layer. An example is 3-layer, connection-oriented, HDLC based communication profile.

### 3.1.31 Confirmed services [IEC 62056-53]

Services involving a single .request primitive at a service element access point, an .indication primitive at a different service element access point and a .confirm primitive at the same service access point as the .request primitive. In DLMS/COSEM confirmed services can be used for establishing and releasing confirmed application associations and for exchanging data with a response from the server.

### 3.1.32 Conformance block [IEC 62056-53], [IEC 62056-62]

A parameter of the COSEM_OPEN service, listing the xDLMS services and features. The conformance block is proposed by the client and negotiated by the server.

### 3.1.33 Conformance testing

See DLMS/COSEM conformance testing.

### 3.1.34 COSEM [IEC 62056-62]

An acronym for COmpanion Specification for Energy Metering. It is an interface model of communicating energy metering equipment, providing a view of the functionality available through the communication interfaces. The modelling uses an object-oriented approach.

### 3.1.35 COSEM Interface object [IEC 62056-62]

An instance of a COSEM interface class. The set of objects instantiated in the logical devices of a physical device model the functionality of the metering equipment as it is seen through its communicating interfaces.

### 3.1.36 COSEM meter model [IEC 62056-62]

COSEM models metering equipment as physical devices, containing one or more logical devices. Each logical device contains a number of COSEM objects, modelling the functionality of the logical device. Each logical device supports one or more application associations with clients. An application association defines the context of the data exchange and the scope of access to the objects and their attributes and methods. Each logical device is uniquely ident ified worldwide by its logical device name. Each physical device must contain a management logical device.

### 3.1.37 Cumulative values [IEC 62056-62]

In COSEM, cumulative values are represented by COSEM objects, which are instances of the interface class “Register”.

### 3.1.38 Current and last average value objects [IEC 62056-62]

In COSEM, current and last average values are the respective attributes of COSEM objects which are instances of interface class "Demand Register", and using the OBIS code of the current value as logical name.

### 3.1.39 Data [IEC 62056-62]

A COSEM interface class. "Data" objects are typically used to store configuration data and parameters.

### 3.1.40 Date and time [IEC 62056-62]

In COSEM, date and time values are represented as attributes with the data type “octet-string”. The formatting of each element is defined precisely.

### 3.1.41 Day_profile_table [IEC 52056-62]

An attribute of the interface class « Activity calendar ». It defines an ordered list of actions and the corresponding activation times for each day type.

### 3.1.42 Daylight saving [IEC 62056-62]

Attributes of the “Clock” interface object controlling the management of daylight saving. The interface class “Schedule” defines the rules for the execution of scripts when the clock is moved forward or backward.

### 3.1.43 Dedicated_Key [IEC 62056-53]

A parameter of the COSEM-OPEN.request service and an element of the xDLMSInitiate.request PDU. It is used when ciphered data communication services (APDU-s) are used.

### 3.1.44 Demand register [IEC 62056-62]

A COSEM interface class used to store a demand value with its associated scaler_unit, status and time information. It provides the current average and last average values. Both block demand and sliding demand calculation is supported. It provides a reset method and a next_period method to terminate an integration period and to start a new one.

### 3.1.45 Device ID [IEC 62056-61], [IEC 62056-62]

Device identifiers defined by the manufacturer and/or by the user. They are generally represented by instances of interface class “Data”.

### 3.1.46 Device Language Message Specification - User Association (DLMS UA)

The provider of maintenance services. It liaises (D liaison) with IEC TC13 WG14.

### 3.1.47 DLMS [IEC 62056-53]

An acronym for Distribution Line Message Specification. It is an application layer specification, independent of the lower layers and thus of the communication channel, designed to support messaging to and from (energy) distribution devices in a computer-integrated environment. It is an international standard established by IEC TC57 and published as IEC 61334-4-41. The concept has been driven forward to become Device Language Message Specification with the objective to provide an interoperable envi ronment for structured modelling and meter data exchange. Applications like remote meter reading, remote control and value added services for metering any kind of energy, like electricity, water, gas or heat are supported.

### 3.1.48 DLMS/COSEM [IEC 62056-53] [IEC 62056-62]

A standard specification using COSEM for interface modelling metering equipment and using DLMS for exchanging data with such metering equipment.

### 3.1.49 DLMS/COSEM compliant

Metering equipment, which has successfully passed the DLMS/COSEM conformance tes t.

### 3.1.50 DLMS/COSEM conformance testing

Verification that an implementation meets the requirements of the DLMS/COSEM standard as specified in the relevant parts of the IEC 62056 series. During the test phase the implementation is referred to as the "Implementation Under Test".

### 3.1.51 DLMS/COSEM- TCP/UDP wrapper

Converts the interface of the COSEM Application layer to the interface of the Internet TCP/UDP protocols.

### 3.1.52 Error values [IEC 62056-61] [IEC 62056-62]

COSEM objects used to represent error conditions of the metering device. They are generally instances of the COSEM interface class “Data”, with data type of the value attribute “octet string”.

### 3.1.53 Event notification [IEC 62056-53]

A non client/server type data communication service used with logical name (LN) referencing. Using the EventNotification.request service, the server application process is able to send an unsolicited notification of the occurrence of an event to the remote client application. The availability of this service is indicated in the xDLMS conformance block and its use is negot iated upon application association establishment.

### 3.1.54 Extended register [IEC 62056-62]

A COSEM interface class modelling a process value with its associated scaler_unit, status and time information and providing a reset method. Extended register objects know the nature of the process value, which is described by the logical name identifying the object.

### 3.1.55 GET [IEC 62056-53]

An xDLMS data communication service used with logical name (LN) referencing to retrieve attributes of COSEM interface objects. The availability of this service is indicated in the xDLMS conformance block and its use is negotiated upon application association establishment.

### 3.1.56 High-level Data Link Control (HDLC) [IEC 62056-46]

Control of data links by means of a bit-oriented protocol using the frame structure defined in ISO/IEC 13239 for information interchange.

### 3.1.57 High Level Security (HLS) [IEC 62056-53] [IEC 62056-62]

An authentication mechanism used to establish the true identity of both the client and the server. High Level Security authentication is typically used when the communication channel offers no intrinsic security and precautions have to be taken against eavesdroppers and against message (password) replay.

### 3.1.58 Identification service [IEC 62056-42]

An optional application level service allowing the client to obtain information, after establishing a physical connection, about the protocol stack implemented in the server. The protocol ident ification service uses directly the data communication services of the physical layer; it bypasses the remaining part of the protocol.

### 3.1.59 InformationReport [IEC 62056-53]

A non client/server type data communication service used with short name (SN) referencing. Using the InformationReport.request service, the server application process is able to send an unsolicited notification of the occurrence of an event to the remote client application. The availability of this service is indicated in the xDLMS conformance block and its use is negot iated upon application association establishment.

### 3.1.60 Instantiation [IEC 62056-62]

The process of creating an interface object of a particular interface class. The interface object has the same set of attributes and methods as the interface class to which it belongs. It has a specific instance identifier, also called the logical name, specifying the meaning of the information it is modelling.

### 3.1.61 Interface Class (IC) [IEC 62056-62]

An abstract entity containing a specific set of attributes and methods and defining their use. Each interface class is identified by its instance_id.

### 3.1.62 Interface modelling [IEC 62056-62]

The process to model the functionality of the metering equipment, as it is seen through its communication interfaces, using COSEM Interface objects.

### 3.1.63 Interface object [IEC 62056-62]

An instance of an interface class. An interface object is identified by the class_id of the interface class to which it belongs, and its own instance_id/logical name. In COSEM, the OBIS codes are used for identifying interface objects.

### 3.1.64 I/O control signals [IEC 62056-61] [IEC 62056-62]

COSEM interface objects representing the status of the I/O lines of the metering equipment.

### 3.1.65 Interoperability

The capability of a data collection system to exchange data with meters of different types and/or from different manufacturers, and the capability of a metering equipment to exchange data with different data collection systems, when both parties are compliant to the DLMS/COSEM specification. Generally, interoperability is required for meter reading and limited programming, while meter configuration may be done using a manufacturer specific programming tool.

### 3.1.66 Logical device [IEC 62056-62]

An abstract entity within a physical device, representing a subset of the functionality modelled using COSEM interface objects. Each physical device must at least contain a “Management logical device”. It may contain further logical devices, e.g. electricity, gas, etc. Information exchange always takes place between an application process running in a data collection system and acting as a client, and an application process running in the logical device and acting as a server, using the client/server paradigm.

### 3.1.67 Logical name [IEC 62056-53], [IEC 62056-62]

The first attribute of any COSEM interface object. Together with the version of the interface class it defines the meaning of the object.

### 3.1.68 Logical Name (LN) referencing [IEC 62056-53], [IEC 62056-62]

A method to access attributes and methods of COSEM interface objects, using the identifier of the COSEM interface class and the COSEM object instance to which these attributes and methods belong. The alternate method is Short Name (SN) referencing.

### 3.1.69 Low Level Security (LLS) [IEC 62056-53] [IEC 62056-62]

An authentication mechanism used to establish the true identity of the client by verifying a password. Low Level Security is used when the communication channel provides adequate security to avoid eavesdropping and message (password) replay.

### 3.1.70 Lower HDLC address [IEC 62056-46]

The data link layer address of a physical device. It is used to support multi-drop configurations.

### 3.1.71 Management logical device [IEC 62056-62]

A mandatory element of any physical device, with a reserved address. It must support an application association to a public client with the lowest security level. Its role is to support revealing the internal structure of the physical device and to support notification of events in the server.

### 3.1.72 Manufacturer specific abstract objects [IEC 62056-62]

Manufacturer specific objects, modelling manufacturer specific abstract information.

### 3.1.73 Manufacturer specific attributes and methods [IEC 62056-62]

Attributes and methods of a standard interface class, which are not present in the definition of the interface class, but added by a manufacturer. Whereas standard attributes and methods have positive indexes, manufacturer specific attributes and methods have negative indexes.

3.1.74 Manufacturer specific class_id [IEC 62056-62] An interface class identifier in the range of 8 192 to 32 767, used for identifying manufacturer specific interface classes.

### 3.1.75 Manufacturer specific interface class [IEC 62056-62]

An interface class having a manufacturer specific set of attributes and methods, and identified by a manufacturer specific class_id.

### 3.1.76 Manufacturer specific OBIS codes [IEC 62056-61]

An OBIS code, in which any of the value groups B to F has a value in the manufacturer specific range.

### 3.1.77 Manufacturer specific objects [IEC 62056-62]

Interface objects, which are manufacturer specific instances of standard interface classes, or instances of manufacturer specific interface classes. They may be used to model information, which cannot be modelled using standard objects. Manufacturer specific objects are allowed to support competition and innovation. Manufacturer specific objects, which are instances of a standard interface class, are identified with manufacturer specific OBIS codes. Data exchange with manufacturer specific objects is possible using the standard data communication services, but for the interpretation of the data, extra information from the manufacturer may be necessary.

### 3.1.78 Ma pping (short names) [IEC 62056-53] [IEC 62056-62]

The process during the design phase of a DLMS/COSEM metering equipment, to assign short names to attributes and methods of COSEM interface objects.

### 3.1.79 Maximum and minimum value objects [IEC 62056-62]

Interface objects representing minimum and/or maximum values of process values. They may be instances of the interface class “Extended register” or “Profile generic”.

### 3.1.80 Measuring algorithm [IEC 62056-61] [IEC 62056-62]

A calculation method, implementing a certain definition for active, reactive or apparent power and energy and power factor. The algorithms differ from each other in the way harmonics and per phase values are handled. They are identified by instances of the interface class “Data”.

### 3.1.81 Media [IEC 62056-61]

A concept allowing handling and identifying measurement data related to various energy types, like electricity, heat, gas and water. The media is identified by the value group A of the OBIS code.

### 3.1.82 Method [IEC 62056-62]

An element of an interface object, used to examine or modify the values of attributes. Methods of COSEM interface classes are generally optional. They may be invoked using the ACTION service (with logical name referencing), the Read, Write or UnconfirmedWrite service (with short name referencing) or by executing a script. If the method is invoked using a data communication service, the server may return data as a response.

### 3.1.83 Method descriptor [IEC 62056-62]

A parameter of the xDLMS method related ACTION service, used with logical name (LN) referencing. A method is fully identified by the COSEM interface class identifier, the COSEM object instance identifier (logical name) and the method identifier within the given object. The ACTION service may refer to a single method or to a list of methods.

### 3.1.84 Multiple references [IEC 62056-53]

A feature provided by xDLMS to refer to more than one short name in a single Read/Write/UnconfirmedWrite service when using SN referencing. The availability of this feature is indicated in the xDLMS conformance block and its use is negotiated upon application association establishment. See also Attribute_0 referencing.

### 3.1.85 Object Identification System (OBIS) [IEC 62056-61]

OBIS defines identification codes for commonly used data items in metering equipment.

### 3.1.86 Parameterised access [IEC 62056-53], [IEC 62056-62]

A feature of COSEM to allow access to just a part of an attribute using the xDLMS services Read/Write when short name (SN) referencing is used. The part of the attribute is identified by specific selective access paramet ers, defined as part of the attribute specification of the COSEM interface class specification. The availability of this feature is indicated in the xDLMS conformance block and its use is negotiated upon application association establishment. See also Selective access.

### 3.1.87 Password [IEC 62056-53] [IEC 62056-62]

Information held by the server and submitted by the client when the Low Level Security (LLS) authentication mechanism is used. It is carried by the Calling/Responding_Authentication_Value parameter of the COSEM-OPEN service.

### 3.1.88 Physical device [IEC 62056-62]

A physical metering equipment, the highest level element used in the COSEM interface model of metering equipment

### 3.1.89 Physical quantity [IEC 62056-61]

A quantity measured by the metering equipment using the appropriate algorithms. Value group C of the OBIS code, identifying the COSEM interface object modelling the quantity, identifies the kind of physical quantity.

### 3.1.90 Power failure handling [IEC 62056-62]

A capability of DLMS/COSEM servers to handle power failure events in a well defined manner. The rules are set in the definition of interface classes “Schedule” and “Activity calendar”.

### 3.1.91 Power failure monitoring [IEC 62056-61] [IEC 62056-62]

Capability of DLMS/COSEM servers to model data concerning power failures. This may be simple counting of events, the cumulation of duration of such events etc.

### 3.1.92 Pre -established association [IEC 62056-53]

An application association which is established without the use of a COSEM-OPEN service and which cannot be released. It can be confirmed or unconfirmed. Pre-established associations are used to simplify communication with simple devices, generally in one way, either from the client to the server or from the server to the client.

### 3.1.93 Preferred readout-values [IEC 62056-62]

A defined set of data stored in the metering equipment, provided as a response to a single GET (LN) or Read (SN) service request.

### 3.1.94 Priority [IEC 62056-53]

A feature of COSEM to handle urgent messages. The availability of this feature is indicated in the xDLMS conformance block and its use is negotiated upon application association establishment. The priority handling feature is available with LN referencing only.

### 3.1.95 Processing methods [IEC 62056-61]

Further processing of a measured physical quantity, like active power, voltage, pressure etc. The processing methods may deliver instantaneous, time integral, energy or demand values and information about crossing set threshold values. They are identified by the value group D of

### 3.1.96 Profile for billing pe riods [IEC 62056-61] [IEC 62056-62]

Profile objects holding a series of data related to a number of billing periods.

### 3.1.97 Profile generic [IEC 62056-62]

A COSEM interface class, based on a generalized concept to store dynamic process values. It collects data by capturing capture_objects, i.e. one or more attributes of other interface objects, Registers, Clock or even other ”Profile generic” objects and placing them in the buffer. The capturing takes place by invoking the “capture” method by an xDLMS service or by executing a script. This may take place occasionally or periodically. The Profile generic object may also use auto-capture. The buffer can be sorted based on a capture_object defined. Various sort methods are available. Selective access to the buffer, either to a value range or to an entry range is available. The buffer may be reset by invoking the Reset method. "Profile generic" objects may be used for storing a series of minimum/maximum values, standard readout values, historical values, load profiles, harmonics and many more.

### 3.1.98 Profile objects [IEC 62056-61] [IEC 62056-62]

COSEM interface objects, instances of the interface class “Profile generic”, holding one or more series of data.

### 3.1.99 Public client [IEC 62056-53]

A client side application process with a reserved Service Access Point (SAP). Its role is to support revealing the structure of a server.

### 3.1.100 Read [IEC 62056-53]

An xDLMS service used with short name (SN) referencing. It is used to get values of attributes or to action methods when a response is expected. The availability of this service is indicated in the xDLMS conformance block and its use is negotiated upon application association establishment.

### 3.1.101 Readout mode and Programming mode [IEC 62056-21] [IEC 62056-62]

Operating modes provided for direct local data exchange in Modes A, B, C and E, as defined in IEC 62056-21. In Mode E, data readout and programming takes places using the COSEM model and the 3-layer, connection-oriented, HDLC based profile.

### 3.1.102 Register [IEC 62056-62]

A COSEM interface class modelling a process value with its associated scaler_unit information and providing a reset method. "Register" objects know the nature of the process value, which is described by the logical name identifying the object.

### 3.1.103 Register activation [IEC 62056-62]

A COSEM interface class used to handle different tariffication structures. It specifies which “Register”, “Extended register” and “Demand register” objects are enabled when a specific activation mask is active. The interface class provides methods to add registers and to add and

### 3.1.104 Registered COSEM names [IEC 62056-53] [IEC 62056-62]

Items used for the COSEM meter model and DLMS/COSEM protocols, which must have globally unique and unambiguous names. These objects are registered by the DLMS User Association and include the following:

• COSEM interface class_id-s and versions; • Standard COSEM object identifiers (OBIS names); • COSEM_Application_Context_Names; • COSEM_Authentication_Mechanism_Names.

### 3.1.105 Register monitor [IEC 62056-62]

A COSEM interface class defining a set of threshold values, an attribute of another interface object to be monitored and a set of scripts to be executed when the attribute monitored crosses a threshold value.

### 3.1.106 Release Request (RLRQ) APDU [IEC 62056-53 Amd.1]

An application protocol data unit (APDU) which may be sent by the client application layer to the server application layer as a result of invoking the COSEM-RELEASE.request service. It is carried by the supporting layer.

### 3.1.107 Release Response (RLRE) APDU [IEC 62056-53 Amd.1]

An application protocol data unit (APDU) which may be sent by the server application layer to the client application layer as a result of invoking the COSEM-RELEASE.response service. It is carried by the supporting layer.

### 3.1.108 Reset [IEC 62056-62]

A method provided by some COSEM interface classes. When invoked, certain attributes are set to an instance specific default value.

### 3.1.109 Reset, indication of source [IEC 62056-62] [IEC 62056-21]

When OBIS codes are used in Mode A to D as defined in IEC 62056-21, some value groups of the OBIS code may be suppressed when they are not relevant. In this case, to allow interpretation of such shortened codes, delimiters are inserted between the value groups. The delimiter between the value groups E and F may carry information about the source of a reset.

### 3.1.110 Response -allowed [IEC 62056-53]

A parameter of the xDLMS_Initiate.request service.

### 3.1.111 SAP_Assignment [IEC 62056-62]

A COSEM interface class, containing information on the assignment of logical devices within a physical device to their Service Access Points. The Service Access Point is a lower layer address or a combination of lower layer addresses.

### 3.1.112 Scaler_unit [IEC 62056-62]

An attribute of the interface classes “Register”, “Extended register” and “Demand register”. It provides information on the unit and the scaler of the value attribute. If the value uses a complex data type, the scaler and unit apply to all elements. IEC 62056-62 defines codes for all units used in COSEM.

### 3.1.113 Schedule [IEC 62056-62]

A COSEM interface class used to model handling time and date related activities within a metering device. A "Schedule" object works together with a "Special days" object. The “entry” attribute includes a list of scripts together with the date and time bound conditions of their execution. Methods allow to add, delete, enable and disable entries. A "Schedule" object may coexist with an "Activity calendar" object and it can even overlap with it.

### 3.1.114 Script [IEC 62056-62]

A feature provided by COSEM to change the value of attributes or to invoke methods of COSEM objects.

### 3.1.115 Script table [IEC 62056-62]

A COSEM interface class, containing a table of script entries and a method to execute any of them. A script entry identifies an attribute of an object to be written or a method of an object to be invoked, and if necessary, a service parameter. Scripts are activated by invoking the execute method of the script table. This may be initiated by another COSEM object within the same logical device or by an external ACTION or Write service. COSEM objects capable of invoking scripts are the “Schedule”, “Activity calendar”, “Single action schedule” and “Register monitor”. Several "Script table" objects are pre-defined.

### 3.1.116 Season_profile [IEC 62056-62]

An attribute of the interface class "Activity calendar". It contains a list defining the starting date of seasons. This list is sorted according to season_start. Each season activates a specific week_profile.

### 3.1.117 Segmentation [IEC 62056-46]

A feature provided by HDLC to transport long service data units in several segments. Using this feature, long APDU-s can be transported by the data link layer between peer application layers in a transparent manner.

### 3.1.118 Selective access [IEC 62056-53] [IEC 62056-62]

A feature of COSEM to allow access to just a part of an attribute using the xDLMS services GET/SET when logical name (LN) referencing is used. The part of the attribute is identified by specific selective access parameters, defined as part of the attribute specification of the COSEM interface class spec ification. The availability of this feature is indicated in the xDLMS conformance block and its use is negotiated upon application association establishment. See also parameterized access.

### 3.1.119 Server [IEC 62056-53], [IEC 62056-62]

In a client/server environment, a communication entity providing services to a client. In DLMS COSEM the application process running in a metering equipment plays the role of the server.

### 3.1.120 Service_Class [IEC 62056-53]

A parameter of the COSEM-OPEN and the GET/SET/ACTION .request services indicating whether the service is invoked in a confirmed or an unconfirmed manner. When the client invokes a service in a confirmed manner, a response is expected from the server.

### 3.1.121 Services provided with logical name (LN) references [IEC 62056-53]

In DLMS/COSEM, clients always use data communication services with logical name (LN) referencing. The server may use either services with logical name (LN) referencing or services with short name (SN) referencing. For LN referencing, DLMS/COSEM defines three client/server type services: the attribute related GET and SET services and the method related ACTION service. A non client/server type service, the EventNotification service is also defined. The xDLMS conformance block indicates the availability of these services and their use is negotiated upon application association establishment. See also Services provided by short name referencing.

### 3.1.122 Services provided with short name (SN) references [IEC 62056-53]

For use with short name (SN) referencing, three client/server type data communication services are defined: the Read, Write and UnconfirmedWrite services. A non client/server type service, the InformationReport service is also defined. The xDLMS conformance block indicates the availability of these services and their use is negotiated upon application association establishment. See also Services provided by logical name referencing.

### 3.1.123 SET [IEC 62056-53]

An xDLMS data communication service used with logical name (LN) referencing to modify attributes of COSEM interface objects. The availability of this service is indicated in the xDLMS conformance block and its use is negotiated upon application association establishment.

### 3.1.124 Short name [IEC 62056-53]

An identifier of a COSEM interface object attribute or method, using the syntax of a DLMS named variable. Short names are assigned during the process of mapping.

### 3.1.125 Short name mapper [IEC 62056-53]

An optional Application Service Element of the client side application layer, which is necessary when the server uses short name referencing. The role of the short name mapper is to map data communication service requests using LN referencing to data communication service requests using SN referencing and to map data communication service responses using SN referencing to data communication service responses using LN referencing.

### 3.1.126 Short Name (SN) referencing [IEC 62056-53], [IEC 62056-53]

A method to access attributes and methods of COSEM interface objects, after first mapping

### 3.1.127 Single action schedule [IEC 62056-62]

A COSEM interface class used to model specific periodic actions in the metering equipment. An instance of this interface class, the “End of billing period” action is pre-defined.

### 3.1.128 Special addresses

Addresses reserved for special purposes, identifying specific application processes or used for broadcasting.

### 3.1.129 Special days table [IEC 62056-62]

A COSEM interface class allowing defining dates, on which a special switching behaviour will override normal switching behaviour. “Special days table” interface objects work in conjunction with the interface objects “Schedule” and “Activity calendar”.

### 3.1.130 Standard readout [IEC 62056-21] [IEC 62056-62]

Pre-defined "Profile generic" objects carrying standard readout value sets, as they would appear when direct local data exchange as defined IEC 62056-21 is used. They may relate to an energy type or a channel.

### 3.1.131 Tariff [IEC 62056-62]

A feature of the OBIS code to identify measurement values related to various tariffs. They are identified with the value of the value group E in the OBIS code.

### 3.1.132 Tariffication [IEC 62056-62]

The capability of COSEM to assign measured values to different tariff periods. Tariffication is modelled by the interface objects "Register Activation", "Schedule", "Activity Calendar" and "Special Days Table".

### 3.1.133 Threshold [IEC 62056-62]

An attribute of the interface class “Register monitor”. It defines a value to which the attribute of the referenced register is compared. See “Register monitor” as well.

### 3.1.134 Time integral values [IEC 62056-61]

COSEM offers different time integral values, calculated starting from different time points and over different time intervals. Such values are represented by COSEM objects, which are instances of interface class "Register" or “Extended Register”. The various time integrals are identified by value group D of the object identifier (OBIS name).

### 3.1.135 Time setting [IEC 62056-62]

The “Clock” interface class offers several mechanisms for setting/adjustment of the clock, including daylight saving. The definition of the “Schedule” interface class defines, which scripts need to be executed after a time setting/adjustment of the clock.

### 3.1.136 Time stamps (in relation with IC "PSTN auto dial") [IEC 62056-62]

The calling_window attribute of the interface class "PSTN auto dial" contains the start and end date/time stamp when the window becomes active or inactive.

### 3.1.137 Time stamp (in relation with billing periods) [IEC 62056-62]

The time stamps of previous data values are part of the captured objects within the COSEM objects representing the data of previous billing periods.

### 3.1.138 Time synchronisation [IEC 62056-62]

The “Clock” interface class offers several mechanisms for time synchronisation, used to correct small deviations between a master clock and a local clock.

### 3.1.139 Unconfirmed services [IEC 62056-46] [IEC 62056-53]

Services involving a single .request primitive at a service element access point, and one or more .indication primitives at different service element access points. In DLMS/COSEM unconfirmed service invocations can be used for establishing unconfirmed application associations and for sending broadcast data from the client to servers.

### 3.1.140 UnconfirmedWrite [IEC 62056-53]

An xDLMS service used with short name (SN) referencing. It is used to set values of attributes, or to action methods. The availability of this service is indicated in the xDLMS conformance block and its use is negot iated upon application association establishment.

### 3.1.141 Unique identifier [IEC 62056-62]

OBIS provides a unique identifier for all and every data within the metering equipment, including not only measurement values, but also abstract values used for configuration or obtaining information about the behaviour of the metering equipment. The ID codes are used for identification of

• logical names of the various instances of the Interface Classes, or objects; • data transmitted through communication lines; • data displayed on the metering equipment.

### 3.1.142 Upper HDLC address [IEC 62056-46]

The data link layer address of a logical device within the physical device.

### 3.1.143 Utility tables [IEC 62056-62]

A COSEM interface class encapsulating ANSI C12.19 Utility tables, both standard and manufacturer specific ones. Each "Utility tables" object encapsulates one utility table.

### 3.1.144 Value group [IEC 62056-61]

An element of the OBIS code. Currently, OBIS codes consist of six value groups.

### 3.1.145 Version (of DLMS) [IEC 62056-53]

An identifier of the DLMS protocol.

### 3.1.146 Version (of an interface class) [IEC 62056-62]

An element of the identifier of a COSEM interface object. The version information is returned when the object_list of the “Association LN” or the “Association SN” interface object is read. In the standard, several versions of the interface classes may co-exist, but within one logical device, all instances of a certain interface class must be of the same version.

### 3.1.147 Week_profile_table [IEC 62056-62]

An attribute of the interface class « Activity calendar ». It defines the name of the day profiles to be used for every day of the week in a particular season.

### 3.1.148 Window size [IEC 62056-46]

The HDLC standard allows transferring more than one frame in a sequence before an acknowledge is due. The send and receive sequence numbers allow acknowledgement with the information of how many frames have been correctly received. The maximum number of consecutive frames is referred to as the window size.

### 3.1.149 Write [IEC 62056-53]

An xDLMS service used with short name (SN) referencing. It is used to set values of attributes or to action methods when no response is expected. The availability of this service is indicated in the xDLMS conformance block and its use is negotiated upon application association establishment.

### 3.1.150 xDLMS [IEC 62056-53]

An extension to the DLMS standard. The main objective of the COSEM approach is to provide a business domain oriented interface object model for metering devices and systems while keeping backward compatibility to the existing DLMS standard. To meet these objectives, COSEM includes an evolution of DLMS. Remaining fully compliant to the DLMS standard, COSEM provides a more metering specific view of the meter through the COSEM interface objects. xDLMS is the application layer service element providing access to the COSEM objects. It contains a few new services, mainly to support LN referencing, and defines additional data types. It defines a new conformance block. The current DLMS version of xDLMS is 6.

## 3.2 Abbreviations

AA Application Association (see 3.1.6)

AARE Application Association REsponse (see 3.1.8

AARQ Application Association ReQuest (see 3.1.7)

ACSE Application Control Service Element (see 3.1.10)

AE Application Entity (see IEC/TR 62051, Term 12.3.4)

APDU Application Layer Protocol Data Unit (see IEC/TR 62051, Term 12.3.11)

COSEM COmpanion Specification for Energy Metering (see 3.1.34)

DLMS Distribution Line Message Specification (see 3.1.47)

DLMS UA Device Language Message Specification - User Association (see 3.1.46)

HDLC High-level Data Link Control (see 3.1.56)

HLS High Level Security (see 3.1.57)

IC Interface Class (see 3.1.61)

ID Identifier (see IEV 714-21-07)

LN Logical Name (see 3.1.67)

LLS Low Level Security (see 3.1.69)

OBIS Object Identification System (see 3.1.85)

OSI Open System Interconnection (see IEV 716-01-20)

PDU Protocol Data Unit (see IEC/TR 62051, Term 12.3.11)

RLRQ Release Request (see 3.1.106)

RLRE Release Response (see 3.1.107)

SAP Service Access Point (see 3.1.111)

SN Short Name (see 3.1.124)

WPDU Wrapper PDU (see IEC/TR 62051, Term 12.3.11)

xDLMS Extended DLMS (see 3.1.150)